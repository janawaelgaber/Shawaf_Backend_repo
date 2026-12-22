from __future__ import annotations

import dataclasses
import time
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from uuid import UUID, uuid4

from shawaf_detection.adapters.base import (
    AttributeAdapter,
    DecodedFrame,
    DetectorAdapter,
    EvidenceSelectorAdapter,
    MediaSource,
    TrackerAdapter,
    VideoDecoder,
)
from shawaf_detection.adapters.placeholders import (
    UnavailableAttributeAdapter,
    UnavailableEvidenceSelector,
    UnavailableTrackerAdapter,
)
from shawaf_detection.concurrency import BackgroundIterator, OrderedWorker
from shawaf_detection.config import PipelineConfig
from shawaf_detection.contracts import (
    PipelineError,
    PipelineWarning,
    Producer,
    RunManifest,
    RunStatus,
    StageEnvelope,
    StageStatus,
    TrackedObservation,
    TrackletRecord,
    VideoMetadata,
    utc_now,
)
from shawaf_detection.sink import JsonlStream, LocalArtifactSink
from shawaf_detection.windows import build_entity_windows


def peak_vram_mb() -> dict[str, float]:
    """Peak GPU memory PyTorch allocated in this process, per CUDA device (MiB); TensorRT engines
    allocate outside PyTorch (see nvidia-smi)."""
    import sys

    torch = sys.modules.get("torch")
    if torch is None or not torch.cuda.is_available():
        return {}
    return {
        f"cuda:{i}": round(torch.cuda.max_memory_allocated(i) / 2**20, 1)
        for i in range(torch.cuda.device_count())
    }


@dataclass(frozen=True, slots=True)
class RunIdentity:
    job_id: UUID
    video_id: UUID
    processing_run_id: UUID

    @classmethod
    def create(cls) -> RunIdentity:
        return cls(job_id=uuid4(), video_id=uuid4(), processing_run_id=uuid4())


@dataclass(frozen=True, slots=True)
class PipelineResult:
    manifest: RunManifest
    artifact_dir: Path


class DetectionPipeline:
    def __init__(
        self,
        *,
        config: PipelineConfig,
        media_path: Path,
        identity: RunIdentity,
        decoder: VideoDecoder,
        detector: DetectorAdapter,
        model_sha256: str,
        tracker: TrackerAdapter | None = None,
        evidence_selector: EvidenceSelectorAdapter | None = None,
        attributes: AttributeAdapter | None = None,
        media_ref: str | None = None,
    ) -> None:
        self.config = config
        self.media_path = media_path
        # video.json media_ref: integration's object-storage key; default the local path
        self.media_ref = media_ref or str(media_path)
        self.identity = identity
        self.decoder = decoder
        self.detector = detector
        self.model_sha256 = model_sha256
        self.tracker = tracker or UnavailableTrackerAdapter()
        self.evidence_selector = evidence_selector or UnavailableEvidenceSelector()
        self.attributes = attributes or UnavailableAttributeAdapter()
        self.tracking_observations: dict[str, list[TrackedObservation]] = {}
        # Busy seconds per stage. With parallel_stages the stages overlap, so their sum can
        # exceed the wall time.
        self.timings: dict[str, float] = {}
        self.artifact_dir = config.output.root / str(identity.processing_run_id)
        self.sink = LocalArtifactSink(self.artifact_dir)
        # state of a run that is built by begin() / add_source() / finish()
        self._manifest: RunManifest | None = None
        self._video: VideoMetadata | None = None
        self._stream: JsonlStream | None = None
        self._stages: dict[str, StageStatus] = {}
        self._sources: list[MediaSource] = []
        self._started = time.perf_counter()
        self._duration_ms = 0
        self._fps = 0.0
        self._frame_offset = 0
        self._frame_count = 0
        self._detection_count = 0
        self._last_timestamp = -1
        self._first_timestamp = 0
        self._finished = False

    def _producer(self, name: str, version: str, config_version: str) -> Producer:
        return Producer(
            model_name=name,
            model_version=version,
            config_version=config_version,
        )

    def _envelope(
        self,
        stage: str,
        producer: Producer,
        status: StageStatus,
        *,
        records: list[dict] | None = None,
        warnings: list[PipelineWarning] | None = None,
        error: PipelineError | None = None,
    ) -> StageEnvelope:
        return StageEnvelope(
            job_id=self.identity.job_id,
            video_id=self.identity.video_id,
            processing_run_id=self.identity.processing_run_id,
            stage=stage,
            producer=producer,
            status=status,
            records=records or [],
            warnings=warnings or [],
            error=error,
        )

    def _write_envelope(self, envelope: StageEnvelope) -> None:
        self.sink.write_json(f"envelopes/{envelope.stage}.json", envelope)

    def _initial_manifest(self) -> RunManifest:
        return RunManifest(
            pipeline_version=self.config.pipeline_version,
            job_id=self.identity.job_id,
            video_id=self.identity.video_id,
            processing_run_id=self.identity.processing_run_id,
            status=RunStatus.RUNNING,
            started_at=utc_now(),
            configuration_sha256=self.config.sha256(),
            model_sha256=self.model_sha256,
        )

    # ------------------------------------------------------------------------------------------
    # A run is begin() -> add_source() once per file -> finish(). run() does this for one file;
    # a video sent in chunks (consecutive parts of one file) calls add_source() once per chunk, so
    # the tracker, detections and observations continue across chunks as if it were one file.
    # ------------------------------------------------------------------------------------------
    def run(self) -> PipelineResult:
        try:
            self.begin()
            self.add_source(self.decoder, self.media_path)
            return self.finish()
        except Exception as exc:
            self.fail(exc)
            raise
        finally:
            self.close()

    def begin(self) -> None:
        """Write the initial manifest and video metadata, load the tracker and the detector."""
        self.sink.initialize()
        self._manifest = self._initial_manifest()
        self.sink.write_json("run.json", self._manifest)
        self._started = time.perf_counter()
        probe = self.decoder.probe()
        self._video = VideoMetadata(
            video_id=self.identity.video_id,
            camera_id=self.config.camera_id,
            media_ref=self.media_ref,
            duration_ms=probe.duration_ms,
            width=probe.width,
            height=probe.height,
        )
        self._duration_ms = probe.duration_ms
        self._fps = probe.fps
        self.sink.write_json("video.json", self._video)
        if self.config.tracking.enabled and self.tracker.available:
            with self._timed("load_tracker"):
                self.tracker.load()
        with self._timed("load_detector"):
            self.detector.load()
        self._stream = JsonlStream(self.artifact_dir / "detections/frame-detections.jsonl")

    def add_source(
        self, decoder: VideoDecoder, media_path: Path, start_ms: int | None = None
    ) -> MediaSource:
        """Detect and track every frame of one file (the whole video, or its next chunk).

        ``start_ms`` places the file's first frame on the video timeline (the chunk's start time in
        the original video). Default: the file's own timestamps when they come after the previous
        chunk (chunks that kept the original timestamps), otherwise right after the previous
        chunk's last frame (chunks whose timestamps restart at 0). Passing start_ms is exact.
        """
        if self._stream is None or self._video is None:
            raise RuntimeError("begin() must be called before add_source()")
        if self._finished:
            raise RuntimeError("the run is already finished")
        probe = decoder.probe() if decoder is not self.decoder else None
        if probe is not None and (probe.width, probe.height) != (
            self._video.width,
            self._video.height,
        ):
            raise ValueError(
                f"chunk {media_path} is {probe.width}x{probe.height}, the video is "
                f"{self._video.width}x{self._video.height}"
            )
        chunk_duration_ms = probe.duration_ms if probe is not None else self._video.duration_ms
        frame_ms = max(1, round(1000 / max(self._fps, 1)))
        first_source = not self._sources
        placement: dict[str, int] = {}

        def placed_frames():
            """The decoder's frames moved onto the video timeline and frame numbering."""
            last_local = None
            for frame in decoder.frames(self.config.detector.sample_every_n_frames):
                if "shift" not in placement:
                    placement["first_local"] = frame.timestamp_ms
                    if start_ms is not None:
                        target = start_ms
                    elif first_source or frame.timestamp_ms > self._last_timestamp:
                        # the file's own timestamps (a chunk that kept the original ones)
                        target = frame.timestamp_ms
                    else:
                        # a chunk whose timestamps restart: where its first frame falls in the
                        # video, from the frames before it and the frame rate (exact for
                        # constant-frame-rate video; pass start_ms otherwise)
                        target = max(
                            self._last_timestamp + 1,
                            self._first_timestamp + round(self._frame_offset * 1000 / self._fps),
                        )
                    placement["shift"] = target - frame.timestamp_ms
                    if first_source:
                        self._first_timestamp = target
                if frame.timestamp_ms - placement["first_local"] > chunk_duration_ms + 1000:
                    raise ValueError("frame timestamp exceeds video duration")
                timestamp = frame.timestamp_ms + placement["shift"]
                if not first_source and last_local is None and timestamp <= self._last_timestamp:
                    raise ValueError(
                        f"chunk {media_path} starts at {timestamp} ms, not after the previous "
                        f"chunk's last frame ({self._last_timestamp} ms)"
                    )
                last_local = frame.frame_index
                placement["last_index"] = frame.frame_index
                yield DecodedFrame(
                    frame_index=frame.frame_index + self._frame_offset,
                    timestamp_ms=timestamp,
                    image=frame.image,
                )

        self._detect_and_track(placed_frames())
        if "shift" not in placement:
            raise ValueError(f"no frames could be decoded from {media_path}")
        shift = placement["shift"]
        decoded = getattr(decoder, "decoded_frames", 0) or placement["last_index"] + 1
        source = MediaSource(
            path=str(media_path),
            shift_ms=shift,
            first_ms=placement["first_local"] + shift,
            last_ms=self._last_timestamp,
            frame_offset=self._frame_offset,
            frames=decoded,  # frames decoded from the file (next file starts at offset + frames)
        )
        self._sources.append(source)
        self._frame_offset += decoded
        if not first_source:
            # the video ends one frame after the last chunk's last frame (a chunk's container
            # duration is not reliable: some files report their end time, others their length)
            self._duration_ms = self._last_timestamp + frame_ms
        return source

    def finish(self) -> PipelineResult:
        """Finalize tracks, select evidence, predict attributes, and write the final manifest."""
        if self._stream is None or self._video is None or self._manifest is None:
            raise RuntimeError("begin() must be called before finish()")
        if not self._sources:
            raise RuntimeError("no video was added to the run")
        self._finished = True
        stages = self._stages
        self._stream.commit()
        self._write_envelope(
            self._envelope(
                "detection",
                self._producer(
                    self.detector.model_name, self.detector.model_version, "detector-v1"
                ),
                StageStatus.COMPLETED,
                records=[
                    {
                        "record_type": "detection_manifest",
                        "detections_ref": "detections/frame-detections.jsonl",
                        "decoded_frame_count": self._frame_count,
                        "detection_count": self._detection_count,
                        "object_labels": ["person"],
                    }
                ],
            )
        )
        stages["detection"] = StageStatus.COMPLETED
        if self._duration_ms != self._video.duration_ms:
            self._video = self._video.model_copy(update={"duration_ms": self._duration_ms})
            self.sink.write_json("video.json", self._video)
        if hasattr(self.tracker, "duration_ms"):
            self.tracker.duration_ms = self._duration_ms
        if len(self._sources) > 1:
            self.sink.write_json(
                "sources.json",
                {"sources": [dataclasses.asdict(source) for source in self._sources]},
            )
        with self._timed("tracking_finalize"):
            tracklets = self._run_tracking(stages)
        with self._timed("evidence"):
            evidence = self._run_evidence(stages, tracklets)
        with self._timed("attributes"):
            self._run_attributes(stages, evidence, tracklets)
        total_warnings = sum(
            status in {StageStatus.SKIPPED, StageStatus.COMPLETED_WITH_WARNINGS}
            for status in stages.values()
        )
        final_status = RunStatus.COMPLETED_WITH_WARNINGS if total_warnings else RunStatus.COMPLETED
        manifest = self._manifest.model_copy(
            update={
                "status": final_status,
                "completed_at": utc_now(),
                "video": self._video,
                "stages": stages,
            }
        )
        metrics = {
            "decoded_frame_count": self._frame_count,
            "detection_count": self._detection_count,
            "detections_ref": "detections/frame-detections.jsonl",
            "wall_time_seconds": round(time.perf_counter() - self._started, 6),
            "parallel_stages": self.config.parallel_stages,
            "tracker_stats": self.tracker.stats() if hasattr(self.tracker, "stats") else {},
            "stage_seconds": {name: round(value, 3) for name, value in self.timings.items()},
            "peak_vram_mb": peak_vram_mb(),
        }
        if len(self._sources) > 1:
            metrics["chunks"] = len(self._sources)
        self.sink.write_json("metrics.json", metrics)
        self.sink.write_json("run.json", manifest)
        self._manifest = manifest
        return PipelineResult(manifest=manifest, artifact_dir=self.artifact_dir)

    def fail(self, exc: BaseException) -> None:
        """Record a failed run: run.json gets status failed and the error."""
        self._finished = True
        if self._stream is not None:
            self._stream.abort()
        manifest = self._manifest or self._initial_manifest()
        stages = self._stages
        stages.setdefault("detection", StageStatus.FAILED)
        error = PipelineError(
            code="PIPELINE_EXECUTION_FAILED",
            message=str(exc) or exc.__class__.__name__,
            retryable=False,
        )
        if not (self.artifact_dir / "envelopes/detection.json").exists():
            self.sink.initialize()
            self._write_envelope(
                self._envelope(
                    "detection",
                    self._producer(
                        self.detector.model_name,
                        self.detector.model_version,
                        "detector-v1",
                    ),
                    StageStatus.FAILED,
                    error=error,
                )
            )
        manifest = manifest.model_copy(
            update={
                "status": RunStatus.FAILED,
                "completed_at": utc_now(),
                "video": self._video,
                "stages": stages,
                "error": error,
            }
        )
        self.sink.write_json("run.json", manifest)
        self._manifest = manifest

    def close(self) -> None:
        self.detector.close()
        self.tracker.close()
        self.evidence_selector.close()
        self.attributes.close()
        self.decoder.close()

    @contextmanager
    def _timed(self, name: str):
        started = time.perf_counter()
        try:
            yield
        finally:
            self.timings[name] = self.timings.get(name, 0.0) + time.perf_counter() - started

    def _add_timing(self, name: str, seconds: float) -> None:
        self.timings[name] = self.timings.get(name, 0.0) + seconds

    def _detect_and_track(self, frames) -> None:
        """Decode (background thread), detect (this thread) and track + write (background
        thread) every frame of one source, in order."""
        assert self._stream is not None
        batch_size = self.config.detector.batch_size
        batch: list[DecodedFrame] = []
        parallel = self.config.parallel_stages
        source = BackgroundIterator(frames, maxsize=2 * batch_size) if parallel else frames
        handle = partial(self._track_and_write, stream=self._stream)
        worker = OrderedWorker(handle, maxsize=2) if parallel else None
        try:
            decode_started = time.perf_counter()
            for frame in source:
                if not parallel:
                    self._add_timing("decode", time.perf_counter() - decode_started)
                if frame.timestamp_ms < self._last_timestamp:
                    raise ValueError("video timestamps must be nonnegative and monotonic")
                self._last_timestamp = frame.timestamp_ms
                batch.append(frame)
                if len(batch) >= batch_size:
                    self._detection_count += self._infer_batch(batch, handle, worker)
                    self._frame_count += len(batch)
                    batch = []
                decode_started = time.perf_counter()
            if batch:
                self._detection_count += self._infer_batch(batch, handle, worker)
                self._frame_count += len(batch)
            if worker is not None:
                worker.finish()
        except BaseException:
            if worker is not None:
                worker.abort()
            raise
        finally:
            if isinstance(source, BackgroundIterator):
                source.close()
                self._add_timing("decode", source.busy_seconds)
            if worker is not None:
                self._add_timing("tracking_and_writing", worker.busy_seconds)

    def _infer_batch(self, batch, handle, worker) -> int:
        with self._timed("detection"):
            records_by_frame = self.detector.predict(batch)
        if len(records_by_frame) != len(batch):
            raise ValueError("detector must return one result list per input frame")
        for frame, records in zip(batch, records_by_frame, strict=True):
            for record in records:
                if record.frame_index != frame.frame_index or record.timestamp_ms != frame.timestamp_ms:
                    raise ValueError("detector changed the frame identity or timestamp")
        item = (batch, records_by_frame)
        if worker is None:
            with self._timed("tracking_and_writing"):
                handle(item)
        else:
            worker.submit(item)
        return sum(len(records) for records in records_by_frame)

    def _track_and_write(self, item, *, stream: JsonlStream) -> None:
        """Per frame and in order: write detections, then update the tracker."""
        batch, records_by_frame = item
        for frame, records in zip(batch, records_by_frame, strict=True):
            for record in records:
                stream.append(record)
            if self.config.tracking.enabled and self.tracker.available:
                update = self.tracker.update(frame, records)
                for tracklet_id, observations in update.observations.items():
                    self.tracking_observations.setdefault(tracklet_id, []).extend(observations)

    def _run_tracking(self, stages: dict[str, StageStatus]) -> list[TrackletRecord]:
        if self.config.tracking.enabled and self.tracker.available:
            tracklets = self.tracker.finalize()
            # Offline stitching (Hybrid + ReID) folds later tracklets into an earlier one.
            for old_id, root_id in getattr(self.tracker, "merged_tracklets", {}).items():
                moved = self.tracking_observations.pop(old_id, [])
                merged = self.tracking_observations.setdefault(root_id, [])
                merged.extend(moved)
                merged.sort(key=lambda item: item.timestamp_ms)
            known_ids = {str(tracklet.tracklet_id) for tracklet in tracklets}
            unexpected = set(self.tracking_observations) - known_ids
            if unexpected:
                raise ValueError(f"tracker returned observations for unknown tracklets: {unexpected}")
            for tracklet in tracklets:
                observations = self.tracking_observations.get(str(tracklet.tracklet_id), [])
                timestamps = [item.timestamp_ms for item in observations]
                if timestamps != sorted(timestamps):
                    raise ValueError("tracklet observations must be timestamp ordered")
                expected_ref = f"observations/{tracklet.tracklet_id}.jsonl"
                if tracklet.observations_ref != expected_ref:
                    raise ValueError(f"tracker observations_ref must be {expected_ref}")
                self.sink.write_jsonl(expected_ref, observations)
            envelope = self._envelope(
                "tracking",
                self._producer(self.tracker.name, self.tracker.version, "tracking-v1"),
                StageStatus.COMPLETED,
                records=[item.model_dump(mode="json") for item in tracklets],
            )
            self._write_envelope(envelope)
            stages["tracking"] = StageStatus.COMPLETED
            return tracklets

        tracker_warning = PipelineWarning(
            code=("TRACKER_NOT_IMPLEMENTED" if self.config.tracking.enabled else "TRACKING_DISABLED"),
            message=(
                "Tracking adapter boundary is ready; no tracker implementation is installed."
                if self.config.tracking.enabled
                else "Tracking is disabled by configuration."
            ),
            affected_ids=[str(self.identity.processing_run_id)],
        )
        tracking = self._envelope(
            "tracking",
            self._producer(self.tracker.name, self.tracker.version, "tracking-v1"),
            StageStatus.SKIPPED,
            warnings=[tracker_warning],
        )
        self._write_envelope(tracking)
        stages["tracking"] = StageStatus.SKIPPED
        return []

    def _run_evidence(
        self, stages: dict[str, StageStatus], tracklets: list[TrackletRecord]
    ) -> list:
        tracked = self._stages.get("tracking") == StageStatus.COMPLETED
        if self.config.evidence.enabled and self.evidence_selector.available and tracked:
            # one file on its own timeline: its path; chunks: every file with its placement
            single = len(self._sources) == 1 and self._sources[0].shift_ms == 0
            media = str(self.media_path) if single else list(self._sources)
            # an empty scene (no tracklets) is a successful stage with no records
            records = (
                self.evidence_selector.select(media, tracklets, self.tracking_observations)
                if tracklets
                else []
            )
            envelope = self._envelope(
                "evidence",
                self._producer(
                    self.evidence_selector.name, self.evidence_selector.version, "evidence-v1"
                ),
                StageStatus.COMPLETED,
                records=[item.model_dump(mode="json") for item in records],
            )
            self._write_envelope(envelope)
            stages["evidence"] = StageStatus.COMPLETED
            return records

        evidence_envelope = self._envelope(
            "evidence",
            self._producer(
                self.evidence_selector.name, self.evidence_selector.version, "evidence-v1"
            ),
            StageStatus.SKIPPED,
            warnings=[
                PipelineWarning(
                    code="TRACKLETS_REQUIRED",
                    message="Track-based evidence selection requires completed tracking.",
                    affected_ids=[],
                )
            ],
        )
        self._write_envelope(evidence_envelope)
        stages["evidence"] = StageStatus.SKIPPED
        return []

    def _run_attributes(
        self, stages: dict[str, StageStatus], evidence: list, tracklets: list[TrackletRecord]
    ) -> None:
        if not evidence and stages.get("evidence") == StageStatus.COMPLETED:
            # nobody to describe (empty scene): completed with no records
            self._write_envelope(
                self._envelope(
                    "attributes",
                    self._producer(self.attributes.name, self.attributes.version, "attributes-v1"),
                    StageStatus.COMPLETED,
                    records=[],
                )
            )
            stages["attributes"] = StageStatus.COMPLETED
            return
        if self.config.attributes.enabled and self.attributes.available and evidence:
            # the windows the attribute records point at (shared architecture, section 6)
            windows = build_entity_windows(
                tracklets,
                evidence,
                processing_run_id=self.identity.processing_run_id,
                video_ref=self._video.media_ref if self._video else str(self.media_path),
            )
            self.sink.write_json(
                "windows.json", {"records": [w.model_dump(mode="json") for w in windows]}
            )
            self.attributes.load()
            records = self.attributes.predict(evidence, windows=windows)
            envelope = self._envelope(
                "attributes",
                self._producer(self.attributes.name, self.attributes.version, "attributes-v1"),
                StageStatus.COMPLETED,
                records=[item.model_dump(mode="json") for item in records],
            )
            self._write_envelope(envelope)
            stages["attributes"] = StageStatus.COMPLETED
            return

        attributes_envelope = self._envelope(
            "attributes",
            self._producer(self.attributes.name, self.attributes.version, "attributes-v1"),
            StageStatus.SKIPPED,
            warnings=[
                PipelineWarning(
                    code="ATTRIBUTE_ADAPTER_NOT_IMPLEMENTED",
                    message="Attribute adapter and track-based evidence are not available.",
                    affected_ids=[],
                )
            ],
        )
        self._write_envelope(attributes_envelope)
        stages["attributes"] = StageStatus.SKIPPED
