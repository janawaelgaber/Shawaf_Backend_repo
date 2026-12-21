"""Reference integration flow: what integration's processing task does, using only the adapters
and media helpers of this package. It writes the same folder layout as ``shawaf-detect run`` (the
stand-in for object storage + PostgreSQL), so both can be compared.

    shawaf-detect run-adapters --video chunk0.mp4 --video chunk1.mp4 ... --config ...

Steps (shared architecture sections 4-7):
 1. for each sequential chunk: ChunkDecoder -> FrameBatch -> TrackingAdapter.predict
    (tracker_state carried over; progress = processed_until_ms)
 2. final FrameBatch (is_final_chunk) -> tracking envelope + observations per tracklet
 3. select_evidence -> evidence crops (EvidenceAsset records, JPEG files)
 4. build_entity_windows -> WindowRecord per tracklet
 5. AttributesAdapter.predict -> attributes envelope
"""

from __future__ import annotations

import dataclasses
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from shawaf_detection.config import PipelineConfig
from shawaf_detection.contracts import (
    PipelineError,
    Producer,
    RunManifest,
    RunStatus,
    StageEnvelope,
    StageStatus,
    TrackletRecord,
    VideoMetadata,
    utc_now,
)
from shawaf_detection.integration.attributes import AttributesAdapter
from shawaf_detection.integration.media import ChunkDecoder, select_evidence
from shawaf_detection.integration.tracking import TrackingAdapter
from shawaf_detection.integration.types import AdapterContext, CropBatch, FrameBatch
from shawaf_detection.pipeline import RunIdentity, peak_vram_mb
from shawaf_detection.sink import LocalArtifactSink
from shawaf_detection.windows import build_entity_windows


def run_video(
    config: PipelineConfig,
    chunks: Sequence[Path],
    identity: RunIdentity,
    *,
    start_ms: Sequence[int | None] | None = None,
    tracking: TrackingAdapter | None = None,
    attributes: AttributesAdapter | None = None,
    progress: Callable[[int, int], None] | None = None,
    media_ref: str | None = None,
) -> Path:
    """Process the chunks of one video (or one whole file) and write the run folder."""
    started = time.perf_counter()
    out = config.output.root / str(identity.processing_run_id)
    sink = LocalArtifactSink(out)
    sink.initialize()
    manifest = RunManifest(
        pipeline_version=config.pipeline_version,
        job_id=identity.job_id,
        video_id=identity.video_id,
        processing_run_id=identity.processing_run_id,
        status=RunStatus.RUNNING,
        started_at=utc_now(),
        configuration_sha256=config.sha256(),
        model_sha256=_model_sha256(config),
    )
    sink.write_json("run.json", manifest)
    stages: dict[str, StageStatus] = {}
    video: VideoMetadata | None = None
    seconds: dict[str, float] = {}
    if tracking is None:
        tracking = TrackingAdapter()
        tracking.load(config)
    try:
        first = ChunkDecoder(chunks[0])
        probe = first.probe
        context = AdapterContext(
            job_id=identity.job_id,
            video_id=identity.video_id,
            processing_run_id=identity.processing_run_id,
            camera_id=config.camera_id,
            fps=probe.fps,
            duration_ms=probe.duration_ms if len(chunks) == 1 else None,
        )
        # 1-2. detection + tracking, chunk after chunk, state carried over
        sources = []
        state = None
        detections = []
        result = None
        for index, path in enumerate(chunks):
            decoder = first if index == 0 else ChunkDecoder(
                path,
                previous=sources,
                fps=probe.fps,
                start_ms=start_ms[index] if start_ms else None,
            )
            if index == 0 and start_ms and start_ms[0] is not None:
                decoder.start_ms = start_ms[0]
            if (decoder.probe.width, decoder.probe.height) != (probe.width, probe.height):
                raise ValueError(f"{path} has another frame size than the first chunk")
            for frames in decoder.batches():
                result = tracking.predict(
                    FrameBatch(identity.video_id, identity.processing_run_id, frames, state), context
                )
                if result.failed:
                    raise RuntimeError(result.envelope["error"]["message"])
                state = result.tracker_state
                detections.extend(result.detections)
                if progress:
                    progress(result.processed_until_ms, result.frames_processed)
            sources.append(decoder.source)
        frame_ms = max(1, round(1000 / probe.fps))
        duration_ms = probe.duration_ms if len(chunks) == 1 else sources[-1].last_ms + frame_ms
        context = dataclasses.replace(context, duration_ms=duration_ms)
        result = tracking.predict(
            FrameBatch(identity.video_id, identity.processing_run_id, [], state, is_final_chunk=True),
            context,
        )
        if result.failed:
            raise RuntimeError(result.envelope["error"]["message"])
        detections.extend(result.detections)
        seconds.update(result.stats.get("seconds", {}))

        video = VideoMetadata(
            video_id=identity.video_id,
            camera_id=config.camera_id,
            media_ref=media_ref or str(Path(chunks[0]).resolve()),
            duration_ms=duration_ms,
            width=probe.width,
            height=probe.height,
        )
        sink.write_json("video.json", video)
        if len(sources) > 1:
            sink.write_json("sources.json", {"sources": [dataclasses.asdict(s) for s in sources]})
        sink.write_jsonl("detections/frame-detections.jsonl", detections)
        _write_envelope(sink, _detection_envelope(context, config, len(detections), result.frames_processed))
        stages["detection"] = StageStatus.COMPLETED

        # observations files, then the tracking envelope that points at them
        tracklets = [TrackletRecord.model_validate(r) for r in result.envelope["records"]]
        for tracklet in tracklets:
            sink.write_jsonl(tracklet.observations_ref, result.observations[str(tracklet.tracklet_id)])
        _write_envelope(sink, result.envelope)
        stages["tracking"] = StageStatus(result.envelope["status"])

        # 3. evidence crops
        evidence = []
        if config.evidence.enabled and tracklets:
            step = time.perf_counter()
            evidence = select_evidence(
                sources, tracklets, result.observations,
                output_dir=out, processing_run_id=identity.processing_run_id, config=config.evidence,
            )  # fmt: skip
            seconds["evidence"] = time.perf_counter() - step
        _write_envelope(
            sink,
            _envelope(
                context, "evidence",
                Producer(model_name="detected-size-diverse-tracklet-crops", model_version="1", config_version="evidence-v1"),
                [e.model_dump(mode="json") for e in evidence],
                StageStatus.COMPLETED if config.evidence.enabled else StageStatus.SKIPPED,
            ),
        )  # fmt: skip
        stages["evidence"] = StageStatus.COMPLETED if config.evidence.enabled else StageStatus.SKIPPED

        # 4-5. windows + attributes (an empty scene: completed with no records)
        if config.attributes.enabled:
            step = time.perf_counter()
            windows = build_entity_windows(
                tracklets, evidence, processing_run_id=identity.processing_run_id, video_ref=video.media_ref
            )
            sink.write_json("windows.json", {"records": [w.model_dump(mode="json") for w in windows]})
            if attributes is None:
                attributes = AttributesAdapter()
                attributes.load(config)
            envelope = attributes.predict(CropBatch(windows, evidence, crop_root=str(out)), context)
            _write_envelope(sink, envelope)
            stages["attributes"] = StageStatus(envelope["status"])
            if envelope["status"] == "failed":
                raise RuntimeError(envelope["error"]["message"])
            seconds["attributes"] = time.perf_counter() - step
        else:
            stages["attributes"] = StageStatus.SKIPPED

        warnings = any(s in {StageStatus.SKIPPED, StageStatus.COMPLETED_WITH_WARNINGS} for s in stages.values())
        sink.write_json(
            "metrics.json",
            {
                "decoded_frame_count": result.frames_processed,
                "detection_count": len(detections),
                "chunks": len(sources),
                "wall_time_seconds": round(time.perf_counter() - started, 3),
                "stage_seconds": {k: round(v, 3) for k, v in seconds.items()},
                "tracker_stats": {k: v for k, v in result.stats.items() if k != "seconds"},
                "peak_vram_mb": peak_vram_mb(),
            },
        )
        manifest = manifest.model_copy(
            update={
                "status": RunStatus.COMPLETED_WITH_WARNINGS if warnings else RunStatus.COMPLETED,
                "completed_at": utc_now(),
                "video": video,
                "stages": stages,
            }
        )
        sink.write_json("run.json", manifest)
        return out
    except Exception as exc:
        stages.setdefault("tracking", StageStatus.FAILED)
        manifest = manifest.model_copy(
            update={
                "status": RunStatus.FAILED,
                "completed_at": utc_now(),
                "video": video,
                "stages": stages,
                "error": PipelineError(
                    code="PIPELINE_EXECUTION_FAILED", message=str(exc) or type(exc).__name__, retryable=False
                ),
            }
        )
        sink.write_json("run.json", manifest)
        raise


def _model_sha256(config: PipelineConfig) -> str:
    import hashlib

    digest = hashlib.sha256()
    with open(config.model_path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _envelope(context, stage, producer, records, status) -> dict[str, Any]:
    return StageEnvelope(
        job_id=context.job_id,
        video_id=context.video_id,
        processing_run_id=context.processing_run_id,
        stage=stage,
        producer=producer,
        status=status,
        records=records,
    ).model_dump(mode="json")


def _detection_envelope(context, config, detections: int, frames: int) -> dict[str, Any]:
    from shawaf_detection.adapters.ultralytics_detector import UltralyticsPersonDetector

    detector = UltralyticsPersonDetector(config.model_path, config.detector, config.device, context.processing_run_id)
    return _envelope(
        context,
        "detection",
        Producer(
            model_name=detector.model_name,
            model_version=detector.model_version,
            config_version="detector-v1",
        ),
        [
            {
                "record_type": "detection_manifest",
                "detections_ref": "detections/frame-detections.jsonl",
                "decoded_frame_count": frames,
                "detection_count": detections,
                "object_labels": ["person"],
            }
        ],
        StageStatus.COMPLETED,
    )


def _write_envelope(sink: LocalArtifactSink, envelope: dict[str, Any]) -> None:
    StageEnvelope.model_validate(envelope)
    sink.write_json(f"envelopes/{envelope['stage']}.json", envelope)
