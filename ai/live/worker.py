"""Standalone SCRUM-118 worker. Only callback IDs leave this process via Celery."""

import logging
import os
import signal
from collections import defaultdict
from datetime import datetime, timezone
from threading import Event, Thread
from uuid import UUID, uuid4

from sqlalchemy import inspect, func, select, update

from ai.contracts.models.live_event import LiveEventCallback
from ai.live.rules import RuleGate
from ai.live.source import FrameSource
from ai.live.status import report
from ai.packages.events import detect_events
from ai.persistence.models import LiveCamera, OutboxCallback
from ai.persistence.session import get_engine, new_session
from ai.registry.loader import load_registry
from ai.workers.queues import HEARTBEAT_SECONDS
from ai.workers.tasks.callbacks import add_pending_callback, publish_callback

logger = logging.getLogger(__name__)
BATCH_FRAMES = 8
EVENT_PATH = "/internal/v1/live-events"


def seed_cameras(worker_id: str):
    # Local stand-ins matching Jana's SeedCameraScopeRepository. Never write these rows.
    rules = [{"label": label.name, **label.model_dump(exclude={"name"})}
             for label in load_registry().labels]
    return [
        LiveCamera(camera_id=UUID(f"00000000-0000-4000-8000-0000000000c{i}"),
                   organization_id=UUID("00000000-0000-4000-8000-0000000000a0"),
                   config_version=0, worker_id=worker_id, monitoring="on", mode="rtsp_pull",
                   rtsp_url=None, rules=rules)
        for i in (1, 2)
    ]


def claim_cameras(worker_id: str, *, fixtures=False):
    with new_session() as session, session.begin():
        session.execute(update(LiveCamera).where(
            LiveCamera.monitoring == "on", LiveCamera.worker_id.is_(None),
        ).values(worker_id=worker_id))
        cameras = session.scalars(select(LiveCamera).where(
            LiveCamera.monitoring == "on", LiveCamera.worker_id == worker_id,
        )).all()
        if fixtures and session.scalar(select(LiveCamera.camera_id).limit(1)) is None:
            return seed_cameras(worker_id)
        return cameras


def record_event(camera, detection, cooldown_s, *, fixture=False):
    label = detection.label.value
    now = datetime.now(timezone.utc)
    with new_session() as session, session.begin():
        # Recheck ownership and configuration after model inference.
        current = session.get(LiveCamera, camera.camera_id, with_for_update=True)
        if fixture:
            if session.scalar(select(LiveCamera.camera_id).limit(1)) is not None:
                return False
            current = camera
        if (current is None or current.worker_id != camera.worker_id
                or current.config_version != camera.config_version
                or current.monitoring != "on" or detection.camera_id != current.camera_id):
            return False

        # Reclaiming a camera after a restart must not reset its cooldown.
        body = OutboxCallback.body
        last = session.scalar(select(func.max(body["sent_at"].astext)).where(
            OutboxCallback.target_path == EVENT_PATH,
            body["camera_id"].astext == str(current.camera_id),
            body["organization_id"].astext == str(current.organization_id),
            body["label"].astext == label,
        ))
        if last and (now - datetime.fromisoformat(last)).total_seconds() < cooldown_s:
            return False
        event = LiveEventCallback(
            camera_id=current.camera_id, organization_id=current.organization_id,
            label=label, score=detection.score, external_event_id=str(uuid4()),
            sent_at=now, sequence=1,
        )
        row = add_pending_callback(session, target_path=EVENT_PATH,
                                   body=event.model_dump(mode="json"), sequence=event.sequence)
    publish_callback(row["outbox_id"])
    return True


def analyze(camera, gate, samples, *, fixture=False):
    detected = detect_events(camera.camera_id, [frame for _, frame in samples])
    grouped = defaultdict(list)
    for detection in detected.detections:
        if 0 <= detection.frame_index < len(samples):
            grouped[detection.frame_index].append(detection)
    # The model scores a window, typically reporting only one source index.
    # Unscored frames are not negative votes. An empty window breaks continuity.
    if not grouped:
        gate.interrupted()
        return
    for index in sorted(grouped):
        timestamp = samples[index][0]
        for detection in gate.confirmed(grouped[index], timestamp):
            label = detection.label.value
            if record_event(camera, detection, gate.rules[label]["cooldown_s"], fixture=fixture):
                gate.last_sent[label] = timestamp


def watch(camera, stop: Event, *, fixture=False):
    source = FrameSource(camera.camera_id, camera.config_version)
    gate = RuleGate(camera.camera_id, camera.rules)
    last_report = None
    samples = []
    try:
        for sample in source.frames(camera.rtsp_url, stop):
            if stop.is_set():
                break
            if sample is None:
                report(camera, False)
                last_report = None
                if samples:
                    analyze(camera, gate, samples, fixture=fixture)
                    samples.clear()
                gate.interrupted()
                continue
            if last_report is None or sample[0] - last_report >= HEARTBEAT_SECONDS:
                report(camera, source.open)
                last_report = sample[0]
            samples.append(sample)
            if len(samples) >= BATCH_FRAMES:
                analyze(camera, gate, samples, fixture=fixture)
                samples.clear()
    except Exception as exc:
        logger.error("Camera %s stopped: %s", camera.camera_id, type(exc).__name__)
    finally:
        report(camera, False)


def supervise(worker_id: str, stop: Event, fixtures=False):
    running = {}
    try:
        while not stop.is_set():
            cameras = claim_cameras(worker_id, fixtures=fixtures)
            desired = {cam.camera_id: cam for cam in cameras}
            for key, (version, thread, cancel) in list(running.items()):
                if key not in desired or desired[key].config_version != version:
                    cancel.set()
                if not thread.is_alive():
                    del running[key]
            for key, camera in desired.items():
                if key in running:
                    continue
                cancel = Event()
                thread = Thread(target=watch, args=(camera, cancel),
                                kwargs={"fixture": inspect(camera).transient},
                                daemon=True)
                thread.start()
                running[key] = (camera.config_version, thread, cancel)
            stop.wait(1)
    finally:
        for _, _, cancel in running.values():
            cancel.set()
        for _, thread, _ in running.values():
            thread.join(timeout=6)


def main():
    worker_id = os.environ["LIVE_WORKER_ID"].strip()
    if not worker_id:
        raise ValueError("LIVE_WORKER_ID must be stable and non-empty")
    stop = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    # Prevent two processes accidentally sharing the same stable name.
    with get_engine().connect() as conn:
        key = func.hashtextextended("live-worker/" + worker_id, 0)
        if not conn.scalar(select(func.pg_try_advisory_lock(key))):
            raise RuntimeError("LIVE_WORKER_ID already running")
        conn.commit()
        try:
            supervise(worker_id, stop, os.getenv("LIVE_SEED_FIXTURES") == "1")
        finally:
            conn.execute(select(func.pg_advisory_unlock(key)))


if __name__ == "__main__":
    main()
