"""Detection + tracking adapter with the shared adapter interface (sections 2 and 5).

    adapter = TrackingAdapter()
    adapter.load("configs/production.optimized.yaml")        # once per worker process
    state = None
    for frames in batches:                                  # in video order, chunk after chunk
        result = adapter.predict(FrameBatch(..., frames, tracker_state=state), context)
        state = result.tracker_state
    result = adapter.predict(FrameBatch(..., [], tracker_state=state, is_final_chunk=True), context)
    result.envelope, result.observations                     # tracklets + their observation files
    adapter.close()

Inside one predict call the detector (main thread) and the tracker (a second thread) overlap, as in
the CLI pipeline. The tracker state lives in this process (GPU tensors, ReID features), so every
batch of a video must go to the same worker process, in order. After a worker restart, process the
video again from its start (the valid checkpoint): record IDs are deterministic per run.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

import numpy as np

from shawaf_detection.adapters.base import DecodedFrame
from shawaf_detection.concurrency import OrderedWorker
from shawaf_detection.config import PipelineConfig, load_config
from shawaf_detection.contracts import (
    DetectionRecord,
    PipelineError,
    Producer,
    StageEnvelope,
    StageStatus,
    TrackedObservation,
    TrackletRecord,
)
from shawaf_detection.integration.types import (
    AdapterContext,
    FrameBatch,
    TrackingResult,
)


def _config(config: PipelineConfig | str | Path, device: str | None) -> PipelineConfig:
    if not isinstance(config, PipelineConfig):
        config = load_config(Path(config))
    if device is not None:
        config = config.model_copy(update={"device": device})
    return config


@dataclass
class TrackerState:
    """One video's tracking session (opaque to integration: pass it back, do not inspect)."""

    video_id: UUID
    processing_run_id: UUID
    detector: Any
    tracker: Any
    width: int
    height: int
    fps: float
    observations: dict[str, list[TrackedObservation]] = field(default_factory=dict)
    last_timestamp_ms: int = -1
    last_frame_index: int = -1
    frames: int = 0
    detections: int = 0
    seconds: dict[str, float] = field(default_factory=dict)

    def add_seconds(self, name: str, value: float) -> None:
        self.seconds[name] = self.seconds.get(name, 0.0) + value


class TrackingAdapter:
    """Person detector + ShawafHybrid tracker (+ ReID) for one worker process."""

    stage = "tracking"

    def __init__(
        self,
        *,
        detector_factory: Callable[[PipelineConfig, UUID], Any] | None = None,
        tracker_factory: Callable[..., Any] | None = None,
    ) -> None:
        self._detector_factory = detector_factory or _default_detector
        self._tracker_factory = tracker_factory or _default_tracker
        self.config: PipelineConfig | None = None

    # -- adapter interface ----------------------------------------------------------------------
    def load(self, config: PipelineConfig | str | Path, device: str | None = None) -> None:
        """Load the models once (they stay in the process cache for every later video)."""
        self.config = _config(config, device)
        warm_id = UUID(int=0)
        detector = self._detector_factory(self.config, warm_id)
        detector.load()
        detector.predict([DecodedFrame(0, 0, np.zeros((720, 1280, 3), dtype=np.uint8))])
        if self.config.tracking.enabled:
            tracker = self._tracker_factory(
                self.config, processing_run_id=warm_id, camera_id=self.config.camera_id,
                width=1280, height=720, fps=30.0, duration_ms=1000,
            )  # fmt: skip
            tracker.load()
            tracker.close()

    def predict(self, batch: FrameBatch, context: AdapterContext) -> TrackingResult:
        if self.config is None:
            raise RuntimeError("load() first")
        state: TrackerState | None = batch.tracker_state
        try:
            if batch.video_id != context.video_id or batch.processing_run_id != context.processing_run_id:
                raise ValueError("FrameBatch and context name different videos or runs")
            if state is None:
                if not batch.frames:
                    if batch.is_final_chunk:
                        raise ValueError("the video has no frames")
                    return TrackingResult(envelope=None, tracker_state=None)
                state = self._start(batch, context)
            elif state.video_id != batch.video_id or state.processing_run_id != batch.processing_run_id:
                raise ValueError("tracker_state belongs to another video or run")
            detections = self._process(state, batch)
            if not batch.is_final_chunk:
                return TrackingResult(
                    envelope=None,
                    tracker_state=state,
                    detections=detections,
                    processed_until_ms=state.last_timestamp_ms,
                    frames_processed=state.frames,
                )
            return self._finish(state, context, detections)
        except Exception as exc:  # noqa: BLE001 - reported as the failed stage envelope
            if state is not None:
                self._release(state)
            return TrackingResult(
                envelope=self._envelope(
                    context,
                    StageStatus.FAILED,
                    error=PipelineError(
                        code="TRACKING_FAILED",
                        message=f"{exc.__class__.__name__}: {exc}",
                        retryable=False,
                    ),
                ),
                tracker_state=None,
                processed_until_ms=state.last_timestamp_ms if state else -1,
                frames_processed=state.frames if state else 0,
            )

    def close(self) -> None:
        """Models stay in the process cache for the next video; call
        shawaf_detection.model_cache.clear() to free them (e.g. before loading other models)."""
        self.config = None

    # -- internals ----------------------------------------------------------------------------
    def _producer(self, state_tracker: Any | None = None) -> Producer:
        assert self.config is not None
        reid = self.config.tracking.reid.enabled
        name = getattr(state_tracker, "name", self.config.tracking.name)
        version = getattr(
            state_tracker, "version", "shawaf-hybrid-reid-v1" if reid else "shawaf-hybrid-v1"
        )
        return Producer(model_name=name, model_version=version, config_version="tracking-v1")

    def _envelope(
        self,
        context: AdapterContext,
        status: StageStatus,
        *,
        records: list[dict] | None = None,
        error: PipelineError | None = None,
        tracker: Any | None = None,
    ) -> dict[str, Any]:
        return StageEnvelope(
            schema_version=context.schema_version,
            job_id=context.job_id,
            video_id=context.video_id,
            processing_run_id=context.processing_run_id,
            stage="tracking",
            producer=self._producer(tracker),
            status=status,
            records=records or [],
            error=error,
        ).model_dump(mode="json")

    def _start(self, batch: FrameBatch, context: AdapterContext) -> TrackerState:
        assert self.config is not None
        first = batch.frames[0].image
        height, width = int(first.shape[0]), int(first.shape[1])
        fps = context.fps or _estimate_fps(batch.frames)
        config = self.config
        detector = self._detector_factory(config, context.processing_run_id)
        detector.load()
        tracker = None
        if config.tracking.enabled:
            tracker = self._tracker_factory(
                config,
                processing_run_id=context.processing_run_id,
                camera_id=context.camera_id,
                width=width,
                height=height,
                fps=fps,
                # replaced by the real duration at the final batch
                duration_ms=context.duration_ms or 2**62,
            )
            tracker.load()
        return TrackerState(
            video_id=batch.video_id,
            processing_run_id=batch.processing_run_id,
            detector=detector,
            tracker=tracker,
            width=width,
            height=height,
            fps=fps,
        )

    def _process(self, state: TrackerState, batch: FrameBatch) -> list[DetectionRecord]:
        assert self.config is not None
        frames = []
        for frame in batch.frames:
            if frame.timestamp_ms <= state.last_timestamp_ms or frame.timestamp_ms < 0:
                raise ValueError(
                    f"frame at {frame.timestamp_ms} ms is not after the previous frame "
                    f"({state.last_timestamp_ms} ms): timestamps must increase over the video"
                )
            if frame.frame_index <= state.last_frame_index:
                raise ValueError("frame_index must increase over the video")
            if frame.image.shape[:2] != (state.height, state.width):
                raise ValueError(
                    f"frame is {frame.image.shape[1]}x{frame.image.shape[0]}, "
                    f"the video is {state.width}x{state.height}"
                )
            state.last_timestamp_ms = frame.timestamp_ms
            state.last_frame_index = frame.frame_index
            frames.append(DecodedFrame(frame.frame_index, frame.timestamp_ms, frame.image))

        detections: list[DetectionRecord] = []

        def track(item) -> None:
            chunk, records_by_frame = item
            if state.tracker is None:
                return
            for frame, records in zip(chunk, records_by_frame, strict=True):
                update = state.tracker.update(frame, records)
                for tracklet_id, observations in update.observations.items():
                    state.observations.setdefault(tracklet_id, []).extend(observations)

        worker = OrderedWorker(track, maxsize=2) if self.config.parallel_stages else None
        size = self.config.detector.batch_size
        try:
            for start in range(0, len(frames), size):
                chunk = frames[start : start + size]
                started = time.perf_counter()
                records_by_frame = state.detector.predict(chunk)
                state.add_seconds("detection", time.perf_counter() - started)
                if len(records_by_frame) != len(chunk):
                    raise ValueError("detector must return one result list per frame")
                for records in records_by_frame:
                    detections.extend(records)
                if worker is None:
                    started = time.perf_counter()
                    track((chunk, records_by_frame))
                    state.add_seconds("tracking", time.perf_counter() - started)
                else:
                    worker.submit((chunk, records_by_frame))
            if worker is not None:
                worker.finish()
        except BaseException:
            if worker is not None:
                worker.abort()
            raise
        finally:
            if worker is not None:
                state.add_seconds("tracking", worker.busy_seconds)
        state.frames += len(frames)
        state.detections += len(detections)
        return detections

    def _finish(
        self, state: TrackerState, context: AdapterContext, detections: list[DetectionRecord]
    ) -> TrackingResult:
        tracklets: list[TrackletRecord] = []
        observations = state.observations
        stats: dict[str, Any] = {}
        if state.tracker is not None:
            frame_ms = max(1, round(1000 / max(state.fps, 1.0)))
            if hasattr(state.tracker, "duration_ms"):
                state.tracker.duration_ms = context.duration_ms or state.last_timestamp_ms + frame_ms
            tracklets = state.tracker.finalize()
            for old_id, root_id in getattr(state.tracker, "merged_tracklets", {}).items():
                moved = observations.pop(old_id, [])
                merged = observations.setdefault(root_id, [])
                merged.extend(moved)
                merged.sort(key=lambda item: item.timestamp_ms)
            known = {str(t.tracklet_id) for t in tracklets}
            unknown = set(observations) - known
            if unknown:
                raise ValueError(f"tracker returned observations for unknown tracklets: {unknown}")
            observations = {tid: observations.get(tid, []) for tid in known}
            if hasattr(state.tracker, "stats"):
                stats = dict(state.tracker.stats())
        stats.update(
            frames=state.frames,
            detections=state.detections,
            seconds={k: round(v, 3) for k, v in state.seconds.items()},
        )
        envelope = self._envelope(
            context,
            StageStatus.COMPLETED if state.tracker is not None else StageStatus.SKIPPED,
            records=[t.model_dump(mode="json") for t in tracklets],
            tracker=state.tracker,
        )
        result = TrackingResult(
            envelope=envelope,
            tracker_state=None,
            observations=observations,
            detections=detections,
            processed_until_ms=state.last_timestamp_ms,
            frames_processed=state.frames,
            stats=stats,
        )
        self._release(state)
        return result

    @staticmethod
    def _release(state: TrackerState) -> None:
        for part in (state.tracker, state.detector):
            if part is not None:
                try:
                    part.close()
                except Exception:  # noqa: BLE001, S110 - releasing after the real outcome
                    pass


def _estimate_fps(frames) -> float:
    stamps = [frame.timestamp_ms for frame in frames[:64]]
    gaps = np.diff(stamps)
    gaps = gaps[gaps > 0]
    return float(1000.0 / np.median(gaps)) if len(gaps) else 30.0


def _default_detector(config: PipelineConfig, processing_run_id: UUID):
    from shawaf_detection.adapters.ultralytics_detector import UltralyticsPersonDetector

    return UltralyticsPersonDetector(
        model_path=config.model_path,
        config=config.detector,
        device=config.device,
        processing_run_id=processing_run_id,
    )


def _default_tracker(config: PipelineConfig, **kwargs: Any):
    from shawaf_detection.adapters.hybrid_tracker import build_tracker

    return build_tracker(config.tracking, device=config.device, **kwargs)
