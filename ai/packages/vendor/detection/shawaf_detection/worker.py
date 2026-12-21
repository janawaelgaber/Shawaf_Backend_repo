"""Long-running pipeline worker for the backend: models load once, videos arrive as runs.

A run is one video. The backend opens a run, sends the video's files in order (the whole file, or
consecutive chunks of it) and then marks it final; the worker processes them one after another on
the GPU, carrying the tracker over from chunk to chunk, and writes one artifact folder per run,
exactly as ``shawaf-detect run`` does for a whole file.

HTTP API (JSON in and out, see BACKEND_INTEGRATION.md):

    GET    /health                      worker state, queue length, loaded models
    POST   /runs                        open a run {run_id?, video_id?, job_id?, camera_id?,
                                        video_path?}; video_path = whole file, run is final
    GET    /runs/{run_id}               run status
    POST   /runs/{run_id}/chunks        next file {path, start_ms?, final?}
    POST   /runs/{run_id}/finish        no more chunks: finalize the run
    DELETE /runs/{run_id}               cancel an unfinished run

Only standard-library HTTP is used (no extra dependencies). Bind it to localhost or a private
network: it reads any local file path it is given. Set SHAWAF_WORKER_TOKEN to require
``Authorization: Bearer <token>`` on every request.
"""

from __future__ import annotations

import hmac
import json
import os
import queue
import re
import sys
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from shawaf_detection.config import PipelineConfig
from shawaf_detection.pipeline import DetectionPipeline, RunIdentity

# Finished runs kept for status queries (oldest dropped first).
KEEP_FINISHED_RUNS = 1000
_RUN_PATH = re.compile(r"^/runs/([^/]+)(/chunks|/finish)?/?$")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _log(message: str) -> None:
    print(f"[worker {_now()}] {message}", file=sys.stderr, flush=True)


class WorkerError(Exception):
    """A request the worker refuses; ``status`` is the HTTP status to answer with."""

    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class Run:
    identity: RunIdentity
    camera_id: str
    status: str = "open"  # open -> processing -> completed | failed | cancelled
    chunks_received: int = 0
    chunks_processed: int = 0
    final: bool = False
    cancel_requested: bool = False
    artifact_dir: str | None = None
    error: str | None = None
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)
    last_activity: float = field(default_factory=time.monotonic)
    pipeline: DetectionPipeline | None = None

    @property
    def finished(self) -> bool:
        return self.status in {"completed", "failed", "cancelled"}

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": str(self.identity.processing_run_id),
            "video_id": str(self.identity.video_id),
            "job_id": str(self.identity.job_id),
            "camera_id": self.camera_id,
            "status": self.status,
            "chunks_received": self.chunks_received,
            "chunks_processed": self.chunks_processed,
            "final": self.final,
            "artifact_dir": self.artifact_dir,
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


PipelineFactory = Callable[[PipelineConfig, Path, RunIdentity], DetectionPipeline]
DecoderFactory = Callable[[Path], Any]


def _default_pipeline_factory(
    config: PipelineConfig, media_path: Path, identity: RunIdentity
) -> DetectionPipeline:
    from shawaf_detection.builder import build_pipeline

    return build_pipeline(config, media_path, identity)


def _default_decoder_factory(path: Path):
    from shawaf_detection.adapters.decoder import PyAVVideoDecoder

    return PyAVVideoDecoder(path)


class PipelineWorker:
    """Runs queued work in one background thread, so the GPU processes one file at a time and the
    chunks of a run stay in order. Runs may be interleaved: each keeps its own tracker."""

    def __init__(
        self,
        config: PipelineConfig,
        *,
        idle_timeout_s: float = 3600.0,
        pipeline_factory: PipelineFactory = _default_pipeline_factory,
        decoder_factory: DecoderFactory = _default_decoder_factory,
    ) -> None:
        self.config = config
        self.idle_timeout_s = idle_timeout_s
        self._pipeline_factory = pipeline_factory
        self._decoder_factory = decoder_factory
        self._runs: dict[str, Run] = {}
        self._lock = threading.Lock()
        self._queue: queue.Queue = queue.Queue()
        self._busy_with: str | None = None
        self._stop = threading.Event()
        self.models_loaded = False
        self.started_at = _now()
        self._thread = threading.Thread(target=self._loop, name="pipeline-worker", daemon=True)
        self._thread.start()

    # ---- model warm-up -------------------------------------------------------------------------
    def preload(self) -> None:
        """Load every model into the process cache (and run the detector once) before the first
        video, so the first run does not pay for it."""
        import numpy as np

        from shawaf_detection.adapters.base import DecodedFrame
        from shawaf_detection.adapters.hybrid_tracker import build_tracker
        from shawaf_detection.adapters.person_attributes import PersonAttributeAdapter
        from shawaf_detection.adapters.ultralytics_detector import UltralyticsPersonDetector

        started = time.perf_counter()
        config, run_id = self.config, UUID(int=0)
        detector = UltralyticsPersonDetector(config.model_path, config.detector, config.device, run_id)
        detector.load()
        detector.predict([DecodedFrame(0, 0, np.zeros((1080, 1920, 3), dtype=np.uint8))])
        if config.tracking.enabled:
            tracker = build_tracker(
                config.tracking, processing_run_id=run_id, camera_id=config.camera_id,
                device=config.device, width=1920, height=1080, fps=30.0, duration_ms=1000,
            )  # fmt: skip
            tracker.load()
            tracker.close()
        if config.attributes.enabled:
            attributes = PersonAttributeAdapter(
                config.attributes, artifact_dir=Path("."), processing_run_id=run_id,
                device=config.device,
            )  # fmt: skip
            attributes.load()
        self.models_loaded = True
        _log(f"models loaded in {time.perf_counter() - started:.1f} s")

    # ---- requests (called from HTTP threads) ---------------------------------------------------
    def create_run(
        self,
        *,
        run_id: str | None = None,
        video_id: str | None = None,
        job_id: str | None = None,
        camera_id: str | None = None,
        video_path: str | None = None,
    ) -> dict[str, Any]:
        identity = RunIdentity(
            job_id=_parse_uuid(job_id, "job_id") or uuid4(),
            video_id=_parse_uuid(video_id, "video_id") or uuid4(),
            processing_run_id=_parse_uuid(run_id, "run_id") or uuid4(),
        )
        if camera_id is not None and (not isinstance(camera_id, str) or not camera_id):
            raise WorkerError(HTTPStatus.BAD_REQUEST, "camera_id must be a non-empty string")
        if video_path is not None:
            _check_chunk(video_path, None, True)
        key = str(identity.processing_run_id)
        with self._lock:
            if key in self._runs:
                raise WorkerError(HTTPStatus.CONFLICT, f"run {key} already exists")
            if (self.config.output.root / key).exists():
                raise WorkerError(HTTPStatus.CONFLICT, f"output folder for run {key} exists")
            self._runs[key] = Run(identity=identity, camera_id=camera_id or self.config.camera_id)
            self._prune()
        _log(f"run {key} opened")
        if video_path is not None:
            self.add_chunk(key, video_path, final=True)
        return self.status(key)

    def add_chunk(
        self, run_id: str, path: Any, start_ms: Any = None, final: Any = False
    ) -> dict[str, Any]:
        _check_chunk(path, start_ms, final)
        with self._lock:
            run = self._get(run_id)
            if run.final or run.finished:
                raise WorkerError(HTTPStatus.CONFLICT, f"run {run_id} takes no more chunks")
            index = run.chunks_received
            run.chunks_received += 1
            run.final = final
            run.updated_at, run.last_activity = _now(), time.monotonic()
            self._queue.put(("chunk", run_id, Path(path), start_ms, index))
            if final:
                self._queue.put(("finish", run_id))
        return self.status(run_id)

    def finish(self, run_id: str) -> dict[str, Any]:
        with self._lock:
            run = self._get(run_id)
            if run.final or run.finished:
                raise WorkerError(HTTPStatus.CONFLICT, f"run {run_id} is already final")
            if run.chunks_received == 0:
                raise WorkerError(HTTPStatus.CONFLICT, f"run {run_id} has no chunk")
            run.final = True
            run.updated_at, run.last_activity = _now(), time.monotonic()
            self._queue.put(("finish", run_id))
        return self.status(run_id)

    def cancel(self, run_id: str) -> dict[str, Any]:
        with self._lock:
            run = self._get(run_id)
            if run.finished:
                raise WorkerError(HTTPStatus.CONFLICT, f"run {run_id} is already {run.status}")
            # takes effect before the run's next queued task; a file in progress completes first
            run.cancel_requested = True
            run.final = True
            self._queue.put(("cancel", run_id, "cancelled by request"))
        return self.status(run_id)

    def status(self, run_id: str) -> dict[str, Any]:
        with self._lock:
            return self._get(run_id).as_dict()

    def health(self) -> dict[str, Any]:
        with self._lock:
            open_runs = sum(not run.finished for run in self._runs.values())
            return {
                "status": "ok" if self._thread.is_alive() else "worker_stopped",
                "models_loaded": self.models_loaded,
                "device": self.config.device,
                "reid": self.config.tracking.enabled and self.config.tracking.reid.enabled,
                "queued_tasks": self._queue.qsize(),
                "busy_with_run": self._busy_with,
                "open_runs": open_runs,
                "started_at": self.started_at,
            }

    def stop(self) -> None:
        self._stop.set()
        self._queue.put(("stop",))
        self._thread.join(timeout=30)

    def wait_idle(self, timeout: float = 60.0) -> None:
        """Block until the queue is empty and no file is in progress (used by tests)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                if self._queue.empty() and self._busy_with is None:
                    return
            time.sleep(0.02)
        raise TimeoutError("worker still busy")

    def _get(self, run_id: str) -> Run:
        run = self._runs.get(run_id)
        if run is None:
            raise WorkerError(HTTPStatus.NOT_FOUND, f"unknown run {run_id}")
        return run

    def _prune(self) -> None:
        finished = [key for key, run in self._runs.items() if run.finished]
        for key in finished[: max(0, len(finished) - KEEP_FINISHED_RUNS)]:
            del self._runs[key]

    # ---- processing (worker thread) ------------------------------------------------------------
    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                task = self._queue.get(timeout=5.0)
            except queue.Empty:
                self._expire_idle_runs()
                continue
            if task[0] == "stop":
                return
            run_id = task[1]
            with self._lock:
                run = self._runs.get(run_id)
                if run is None or run.finished:
                    continue
                self._busy_with = run_id
            try:
                if run.cancel_requested:
                    self._end(run, "cancelled", "cancelled by request")
                elif task[0] == "chunk":
                    self._process_chunk(run, *task[2:])
                elif task[0] == "finish":
                    self._finish(run)
                elif task[0] == "cancel":
                    self._end(run, "cancelled", task[2])
            except Exception as exc:  # noqa: BLE001 - recorded on the run, the worker goes on
                _log(f"run {run_id} failed: {exc}\n{traceback.format_exc()}")
                self._end(run, "failed", str(exc) or exc.__class__.__name__, exc)
            finally:
                with self._lock:
                    self._busy_with = None

    def _process_chunk(self, run: Run, path: Path, start_ms: int | None, index: int) -> None:
        started = time.perf_counter()
        with self._lock:
            run.status = "processing"
            run.updated_at = _now()
        if run.pipeline is None:
            config = self.config.model_copy(update={"camera_id": run.camera_id})
            run.pipeline = self._pipeline_factory(config, path, run.identity)
            run.artifact_dir = str(run.pipeline.artifact_dir.resolve())
            run.pipeline.begin()
            run.pipeline.add_source(run.pipeline.decoder, path, start_ms)
        else:
            decoder = self._decoder_factory(path)
            try:
                run.pipeline.add_source(decoder, path, start_ms)
            finally:
                decoder.close()
        with self._lock:
            run.chunks_processed += 1
            run.updated_at, run.last_activity = _now(), time.monotonic()
        _log(
            f"run {run.identity.processing_run_id} chunk {index} ({path.name}) "
            f"in {time.perf_counter() - started:.1f} s"
        )

    def _finish(self, run: Run) -> None:
        if run.pipeline is None:
            raise RuntimeError("no chunk was processed")
        started = time.perf_counter()
        result = run.pipeline.finish()
        run.pipeline.close()
        run.pipeline = None
        with self._lock:
            run.status = "completed"
            run.artifact_dir = str(result.artifact_dir.resolve())
            run.updated_at = _now()
        _log(
            f"run {run.identity.processing_run_id} completed ({result.manifest.status}), "
            f"finalized in {time.perf_counter() - started:.1f} s"
        )

    def _end(
        self, run: Run, status: str, message: str, exc: BaseException | None = None
    ) -> None:
        """Fail or cancel a run: its run.json records the error, its memory is released."""
        if run.pipeline is not None:
            try:
                run.pipeline.fail(exc or RuntimeError(message))
            except Exception as fail_error:  # noqa: BLE001 - keep the original error
                _log(f"could not record the failure of run {run.identity.processing_run_id}: {fail_error}")
            finally:
                try:
                    run.pipeline.close()
                finally:
                    run.pipeline = None
        with self._lock:
            run.status = status
            run.error = message
            run.final = True
            run.updated_at = _now()
        _log(f"run {run.identity.processing_run_id} {status}: {message}")

    def _expire_idle_runs(self) -> None:
        now = time.monotonic()
        with self._lock:
            idle = [
                run
                for run in self._runs.values()
                if not run.finished
                and not run.final
                and now - run.last_activity > self.idle_timeout_s
            ]
        for run in idle:
            self._end(run, "failed", f"no chunk received for {self.idle_timeout_s:.0f} s")


def _check_chunk(path: Any, start_ms: Any, final: Any) -> None:
    if not isinstance(path, str) or not os.path.isabs(path):
        raise WorkerError(HTTPStatus.BAD_REQUEST, "path must be an absolute file path")
    if not Path(path).is_file():
        raise WorkerError(HTTPStatus.BAD_REQUEST, f"no such file: {path}")
    if start_ms is not None and (
        not isinstance(start_ms, int) or isinstance(start_ms, bool) or start_ms < 0
    ):
        raise WorkerError(HTTPStatus.BAD_REQUEST, "start_ms must be a non-negative integer")
    if not isinstance(final, bool):
        raise WorkerError(HTTPStatus.BAD_REQUEST, "final must be true or false")


def _parse_uuid(value: Any, name: str) -> UUID | None:
    if value is None:
        return None
    try:
        return UUID(str(value))
    except ValueError as exc:
        raise WorkerError(HTTPStatus.BAD_REQUEST, f"{name} must be a UUID") from exc


# ---- HTTP ----------------------------------------------------------------------------------------
def make_handler(worker: PipelineWorker, token: str | None = None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "shawaf-worker/1"

        def log_message(self, format: str, *args: Any) -> None:
            return None  # requests are logged by the worker itself

        def _send(self, status: HTTPStatus, body: dict[str, Any]) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if not length:
                return {}
            try:
                body = json.loads(self.rfile.read(length))
            except json.JSONDecodeError as exc:
                raise WorkerError(HTTPStatus.BAD_REQUEST, "body must be JSON") from exc
            if not isinstance(body, dict):
                raise WorkerError(HTTPStatus.BAD_REQUEST, "body must be a JSON object")
            return body

        def _authorized(self) -> bool:
            if not token:
                return True
            given = self.headers.get("Authorization", "")
            return hmac.compare_digest(given.encode(), f"Bearer {token}".encode())

        def _handle(self, method: str) -> None:
            try:
                if not self._authorized():
                    raise WorkerError(HTTPStatus.UNAUTHORIZED, "missing or wrong token")
                path = self.path.split("?", 1)[0]
                if method == "GET" and path.rstrip("/") == "/health":
                    return self._send(HTTPStatus.OK, worker.health())
                if method == "POST" and path.rstrip("/") == "/runs":
                    body = self._body()
                    allowed = {"run_id", "video_id", "job_id", "camera_id", "video_path"}
                    if set(body) - allowed:
                        raise WorkerError(
                            HTTPStatus.BAD_REQUEST, f"unknown fields: {sorted(set(body) - allowed)}"
                        )
                    return self._send(HTTPStatus.CREATED, worker.create_run(**body))
                match = _RUN_PATH.match(path)
                if not match:
                    raise WorkerError(HTTPStatus.NOT_FOUND, f"no route {method} {path}")
                run_id, action = match.group(1), match.group(2)
                if method == "GET" and action is None:
                    return self._send(HTTPStatus.OK, worker.status(run_id))
                if method == "DELETE" and action is None:
                    return self._send(HTTPStatus.ACCEPTED, worker.cancel(run_id))
                if method == "POST" and action == "/chunks":
                    body = self._body()
                    if set(body) - {"path", "start_ms", "final"}:
                        raise WorkerError(HTTPStatus.BAD_REQUEST, "fields: path, start_ms, final")
                    return self._send(
                        HTTPStatus.ACCEPTED,
                        worker.add_chunk(
                            run_id, body.get("path"), body.get("start_ms"), body.get("final", False)
                        ),
                    )
                if method == "POST" and action == "/finish":
                    return self._send(HTTPStatus.ACCEPTED, worker.finish(run_id))
                raise WorkerError(HTTPStatus.METHOD_NOT_ALLOWED, f"{method} not allowed on {path}")
            except WorkerError as exc:
                self._send(exc.status, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001 - answer instead of dropping the connection
                _log(f"request {method} {self.path} failed: {exc}\n{traceback.format_exc()}")
                self._send(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

        def do_GET(self) -> None:
            self._handle("GET")

        def do_POST(self) -> None:
            self._handle("POST")

        def do_DELETE(self) -> None:
            self._handle("DELETE")

    return Handler


def serve(
    config: PipelineConfig,
    host: str = "127.0.0.1",
    port: int = 8700,
    *,
    preload: bool = True,
    idle_timeout_s: float = 3600.0,
) -> None:
    worker = PipelineWorker(config, idle_timeout_s=idle_timeout_s)
    if preload:
        worker.preload()
    token = os.environ.get("SHAWAF_WORKER_TOKEN") or None
    server = ThreadingHTTPServer((host, port), make_handler(worker, token))
    _log(
        f"listening on http://{host}:{port} (device {config.device}, "
        f"token {'required' if token else 'off'})"
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        worker.stop()
