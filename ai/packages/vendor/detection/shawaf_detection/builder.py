"""Builds a DetectionPipeline with the production adapters (shared by the CLI and the worker)."""

from __future__ import annotations

from pathlib import Path

from shawaf_detection.config import PipelineConfig
from shawaf_detection.pipeline import DetectionPipeline, RunIdentity


def build_pipeline(
    config: PipelineConfig, media_path: Path, identity: RunIdentity, media_ref: str | None = None
) -> DetectionPipeline:
    """A pipeline for ``media_path`` (the video, or the first chunk of a video sent in chunks).
    Models come from the process-wide cache, so a long-running process loads them once."""
    from shawaf_detection.adapters.decoder import PyAVVideoDecoder
    from shawaf_detection.adapters.evidence_selector import QualityEvidenceSelector
    from shawaf_detection.adapters.hybrid_tracker import build_tracker
    from shawaf_detection.adapters.person_attributes import PersonAttributeAdapter
    from shawaf_detection.adapters.ultralytics_detector import UltralyticsPersonDetector

    try:
        if not media_path.is_file():
            raise FileNotFoundError(media_path)
        decoder = PyAVVideoDecoder(media_path)
        try:
            probe = decoder.probe()
        except Exception:
            decoder.close()
            raise
    except Exception as exc:
        _record_unreadable_video(config, identity, exc)
        raise
    artifact_dir = config.output.root / str(identity.processing_run_id)
    detector = UltralyticsPersonDetector(
        model_path=config.model_path,
        config=config.detector,
        device=config.device,
        processing_run_id=identity.processing_run_id,
    )
    tracker = build_tracker(
        config.tracking,
        processing_run_id=identity.processing_run_id,
        camera_id=config.camera_id,
        device=config.device,
        width=probe.width,
        height=probe.height,
        fps=probe.fps,
        duration_ms=probe.duration_ms,
    )
    evidence_selector = QualityEvidenceSelector(
        config.evidence,
        artifact_dir=artifact_dir,
        processing_run_id=identity.processing_run_id,
    )
    attributes = PersonAttributeAdapter(
        config.attributes,
        artifact_dir=artifact_dir,
        processing_run_id=identity.processing_run_id,
        device=config.device,
    )
    return DetectionPipeline(
        config=config,
        media_path=media_path,
        identity=identity,
        decoder=decoder,
        detector=detector,
        model_sha256=detector.model_sha256,
        tracker=tracker,
        evidence_selector=evidence_selector,
        attributes=attributes,
        media_ref=media_ref,
    )


def _record_unreadable_video(config: PipelineConfig, identity: RunIdentity, exc: Exception) -> None:
    """A video that cannot be opened is an explicit failed run: run.json with the error."""
    import hashlib

    from shawaf_detection.contracts import PipelineError, RunManifest, RunStatus, utc_now
    from shawaf_detection.sink import LocalArtifactSink

    digest = hashlib.sha256()
    if config.model_path.is_file():
        with config.model_path.open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
    now = utc_now()
    sink = LocalArtifactSink(config.output.root / str(identity.processing_run_id))
    sink.initialize()
    sink.write_json(
        "run.json",
        RunManifest(
            pipeline_version=config.pipeline_version,
            job_id=identity.job_id,
            video_id=identity.video_id,
            processing_run_id=identity.processing_run_id,
            status=RunStatus.FAILED,
            started_at=now,
            completed_at=now,
            configuration_sha256=config.sha256(),
            model_sha256=digest.hexdigest(),
            error=PipelineError(
                code="VIDEO_UNREADABLE",
                message=f"{exc.__class__.__name__}: {exc}",
                retryable=False,
            ),
        ),
    )
