"""Disposable PostgreSQL tests using the existing SCRUM-138 schema."""

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import datetime, timezone
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import sessionmaker

from ai.api.main import app
from ai.api.routes import clip_jobs
from ai.contracts.hmac import sign
from ai.contracts.packages import Detection, DetectionList, IndexResult
from ai.live import worker
from ai.live.rules import RuleGate
from ai.live.source import SAMPLE
from ai.persistence import session as db
from ai.persistence.models import ClipJob, Job, LiveCamera, OutboxCallback
from ai.pipeline import jobs, runner
from ai.workers.celery_app import RetryablePipelineError
from ai.workers.tasks import callbacks, clips


@pytest.fixture
def ids():
    return {key: uuid4() for key in ("job_id", "camera_id", "organization_id", "video_id",
                                     "clip_job_id", "result_id")}


@pytest.fixture
def database(monkeypatch, ids):
    url = os.getenv("SCRUM134_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires a disposable migrated PostgreSQL database")
    engine = create_engine(url)
    assert engine.url.database.endswith("_test")
    monkeypatch.setattr(db, "get_engine", lambda: engine)
    monkeypatch.setattr(jobs, "get_engine", lambda: engine)
    monkeypatch.setattr(callbacks.deliver, "delay", Mock())
    sessions = sessionmaker(engine)
    try:
        yield sessions
    finally:
        with sessions.begin() as session:
            for name in ("camera_id", "job_id", "clip_job_id"):
                session.execute(delete(OutboxCallback).where(
                    OutboxCallback.body[name].astext == str(ids[name])))
            for model, name in [(Job, "job_id"), (ClipJob, "clip_job_id"), (LiveCamera, "camera_id")]:
                session.execute(delete(model).where(getattr(model, name) == ids[name]))
        engine.dispose()


@pytest.fixture
def request_api(monkeypatch):
    monkeypatch.setenv("NEST_TO_AI_HMAC_SECRET", "test")
    with TestClient(app) as client:
        def request(method, path, body=None, secret="test"):
            path = "/internal/v1/" + path
            stamp = str(int(time.time()))
            raw = json.dumps(body).encode() if body else b""
            return client.request(method, path, content=raw, headers={
                "Content-Type": "application/json", "X-Shawaf-Service": "backend",
                "X-Shawaf-Signature": "v1=" + sign(secret, stamp, method, path, raw),
                "X-Request-Id": str(uuid4()), "X-Shawaf-Timestamp": stamp,
            })
        yield request


def messages(database, field, value):
    with database() as session:
        return session.scalars(select(OutboxCallback.body).where(
            OutboxCallback.body[field].astext == str(value)
        ).order_by(OutboxCallback.sequence)).all()


@pytest.mark.parametrize("case", ["completed", "unconnected", "corrupt", "temporary"])
def test_pipeline(case, ids, database, monkeypatch, tmp_path):
    key = ids["job_id"]
    with database.begin() as session:
        session.add(Job(job_id=key, organization_id=ids["organization_id"], video_id=ids["video_id"],
                        camera_id=ids["camera_id"], media_ref="videos/mock.mp4",
                        content_type="video/mp4", size_bytes=100, pipeline_version="v1", attempt=1,
                        requested_at=datetime.now(timezone.utc)))
    sample = SAMPLE
    if case == "corrupt":
        sample = tmp_path / "bad.mp4"
        sample.write_bytes(b"bad")
    download = Mock(side_effect=lambda ref: nullcontext(sample))
    monkeypatch.setattr(runner.storage, "download", download)
    if case == "temporary":
        download.side_effect = TimeoutError()
        with pytest.raises(RetryablePipelineError):
            runner.process_video(key, can_retry=True)
        download.side_effect = lambda ref: nullcontext(sample)
    monkeypatch.setenv("PACKAGE_MODE", "unconnected")
    index = Mock(wraps=runner.index_video)
    if case != "unconnected":
        index.return_value = IndexResult(status="completed", video_id=ids["video_id"])
    monkeypatch.setattr(runner, "index_video", index)
    runner.process_video(key, can_retry=False)
    runner.process_video(key, can_retry=False)
    data = messages(database, "job_id", key)
    assert callbacks.deliver.delay.call_count == len(data)
    assert data[0]["stage"] == "probe"
    assert [b["sequence"] for b in data] == list(range(1, len(data) + 1))
    if case == "corrupt":
        index.assert_not_called()
        assert len(data) == 2 and data[1]["failed_stage"] == "probe"
    else:
        index.assert_called_once_with(str(sample), ids["video_id"], ids["organization_id"], ids["camera_id"])
        assert len(data) == 3 and data[1]["stage"] == "index"
        if case == "unconnected":
            assert data[2]["failed_stage"] == "index" and data[2]["error"] == "MODELS_NOT_CONNECTED"
        else:
            assert data[2]["media_info"]["duration_ms"] == 35000


@pytest.fixture
def clip(ids):
    body = {k: str(ids[k]) for k in ("clip_job_id", "organization_id", "video_id", "result_id")}
    return dict(body, media_ref="videos/test.mp4", playback_start_ms=120, playback_end_ms=5000,
                encoding_profile="h264_720p")


def test_clip_rejections(ids, database, request_api, clip, monkeypatch):
    monkeypatch.setattr(clip_jobs, "duration_ms", lambda *args: 150000)
    publish = Mock()
    monkeypatch.setattr(clip_jobs.celery_app, "send_task", publish)
    assert request_api("POST", "clip-jobs", clip, secret="wrong").status_code == 401
    for invalid in [
        {"playback_end_ms": 160000, "playback_start_ms": 50000}, {"playback_end_ms": 120121},
        {"playback_start_ms": -1}, {"playback_end_ms": 100}, {"encoding_profile": "other"},
        {"processing_run_id": str(uuid4())},
    ]:
        result = request_api("POST", "clip-jobs", {**clip, **invalid})
        assert result.status_code == 400 and result.json()["error"]["code"] == "VALIDATION_FAILED"
    publish.assert_not_called()
    with database() as session:
        assert session.get(ClipJob, ids["clip_job_id"]) is None


@pytest.mark.parametrize("success", [True, False])
def test_clip_one_cut(ids, database, request_api, clip, monkeypatch, success):
    key = ids["clip_job_id"]
    publish = Mock()
    monkeypatch.setattr(clip_jobs.celery_app, "send_task", publish)
    monkeypatch.setattr(clip_jobs, "duration_ms", lambda *args: 5000)
    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(request_api, "POST", "clip-jobs", clip) for _ in range(2)]
        assert [future.result().status_code for future in requests] == [202, 202]
    publish.assert_called_once_with("media.cut_clip", args=[str(key)], retry=False)
    ref = "clips/test.mp4" if success else None
    cut = Mock(return_value=ref, side_effect=None if success else OSError())
    monkeypatch.setattr(clips, "create_clip", cut)
    clips.cut_clip.run(str(key))
    clips.cut_clip.run(str(key))
    cut.assert_called_once()
    assert messages(database, "clip_job_id", key) == [
        dict(clip_job_id=str(key), state="ready" if success else "failed", clip_ref=ref, sequence=1)
    ]
    replay = request_api("POST", "clip-jobs", clip)
    assert replay.status_code == (200 if success else 202)
    assert replay.json()["data"].get("clip_ref") == ref
    assert request_api("POST", "clip-jobs", {**clip, "organization_id": str(uuid4())}).status_code != 200
    publish.assert_called_once()


def test_live_integration(ids, database, request_api, monkeypatch):
    key = ids["camera_id"]
    path = f"live-streams/{key}"
    rule = dict(label="fight", min_score=.8, min_duration_ms=1000, cooldown_s=60)
    stream = dict(camera_id=str(key), config_version=2, mode="rtsp_pull", rtsp_url=None,
                  rules=[rule], monitoring="on")
    body = dict(organization_id=str(ids["organization_id"]), stream=stream)
    assert request_api("PUT", path, body).json()["data"]["worker_id"] is None
    camera = next(c for c in worker.claim_cameras("live-0") if c.camera_id == key)
    assert camera.worker_id == "live-0"
    assert all(c.camera_id != key for c in worker.claim_cameras("other"))
    assert key in {c.camera_id for c in worker.claim_cameras("live-0")}
    assert request_api("PUT", path, body).json()["data"]["worker_id"] == "live-0"
    stale = {**body, "stream": {**stream, "config_version": 1}}
    assert request_api("PUT", path, stale).status_code == 409
    det = DetectionList(detections=[Detection(camera_id=key, label="fight", score=.85, frame_index=i)
                                    for i in range(3)])
    monkeypatch.setattr(worker, "detect_events", lambda *args: det)
    for _ in range(2):
        worker.analyze(camera, RuleGate(key, camera.rules), [(i, object()) for i in range(3)])
    event, = messages(database, "camera_id", key)
    assert event["organization_id"] == body["organization_id"] and event["label"] == "fight"
    assert set(event) == {"camera_id", "organization_id", "label", "score", "sequence",
                          "external_event_id", "sent_at"}
    assert request_api("DELETE", path).status_code == 200
    assert request_api("DELETE", path).status_code == 200
    assert not worker.record_event(camera, det.detections[0], 0)
    assert callbacks.deliver.delay.call_count == 1
