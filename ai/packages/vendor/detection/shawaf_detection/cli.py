from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError

from shawaf_detection.config import load_config
from shawaf_detection.contracts import (
    AttributeRecord,
    DetectionRecord,
    EvidenceAsset,
    RunManifest,
    StageEnvelope,
    TrackedObservation,
    TrackletRecord,
    VideoMetadata,
    WindowRecord,
)
from shawaf_detection.pipeline import RunIdentity


def _uuid(value: str | None) -> UUID | None:
    return UUID(value) if value else None


def run_command(args: argparse.Namespace) -> int:
    result = _run_pipeline(args)
    print(
        json.dumps(
            {
                "status": result.manifest.status,
                "processing_run_id": str(result.manifest.processing_run_id),
                "artifact_dir": str(result.artifact_dir),
            },
            indent=2,
        )
    )
    return 0


def run_batch_command(args: argparse.Namespace) -> int:
    """Several videos in one process: models load once (see model_cache)."""
    import time

    results = []
    for video in args.videos:
        started = time.perf_counter()
        run_args = argparse.Namespace(
            config=args.config, video=video, job_id=None, video_id=None, run_id=None
        )
        result = _run_pipeline(run_args)
        seconds = round(time.perf_counter() - started, 3)
        print(f"[batch] {video.name}: {result.manifest.status} in {seconds} s", file=sys.stderr)
        results.append(
            {
                "video": str(video),
                "status": result.manifest.status,
                "processing_run_id": str(result.manifest.processing_run_id),
                "artifact_dir": str(result.artifact_dir),
                "seconds": seconds,
            }
        )
    print(json.dumps(results, indent=2))
    return 0


def _run_pipeline(args: argparse.Namespace):
    from shawaf_detection.builder import build_pipeline

    config = load_config(args.config)
    media_path = args.video.resolve()
    generated = RunIdentity.create()
    identity = RunIdentity(
        job_id=_uuid(args.job_id) or generated.job_id,
        video_id=_uuid(args.video_id) or generated.video_id,
        processing_run_id=_uuid(args.run_id) or generated.processing_run_id,
    )
    if getattr(args, "camera_id", None):
        config = config.model_copy(update={"camera_id": args.camera_id})
    return build_pipeline(config, media_path, identity, getattr(args, "media_ref", None)).run()


def validate_command(args: argparse.Namespace) -> int:
    artifact_dir = args.artifact_dir
    manifest = RunManifest.model_validate_json((artifact_dir / "run.json").read_text())
    envelopes = {}
    for path in sorted((artifact_dir / "envelopes").glob("*.json")):
        envelope = StageEnvelope.model_validate_json(path.read_text())
        envelopes[envelope.stage] = envelope.status
    print(
        json.dumps(
            {
                "valid": True,
                "processing_run_id": str(manifest.processing_run_id),
                "status": manifest.status,
                "stages": envelopes,
            },
            indent=2,
        )
    )
    return 0


def schema_command(args: argparse.Namespace) -> int:
    models = {
        "video-metadata": VideoMetadata,
        "detection-record": DetectionRecord,
        "tracklet-record": TrackletRecord,
        "tracked-observation": TrackedObservation,
        "evidence-asset": EvidenceAsset,
        "window-record": WindowRecord,
        "attribute-record": AttributeRecord,
        "stage-envelope": StageEnvelope,
        "run-manifest": RunManifest,
    }
    args.output.mkdir(parents=True, exist_ok=True)
    for name, model in models.items():
        path = args.output / f"{name}.schema.json"
        path.write_text(json.dumps(model.model_json_schema(), indent=2, sort_keys=True) + "\n")
    print(json.dumps({"schemas": len(models), "output": str(args.output)}, indent=2))
    return 0


def doctor_command(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    modules = ["av", "cv2", "numpy", "pydantic", "torch", "timm", "ultralytics"]
    checks: dict[str, bool] = {
        f"python_module:{name}": importlib.util.find_spec(name) is not None for name in modules
    }
    checks["detector_checkpoint"] = config.model_path.is_file()
    checks["attribute_checkpoint"] = config.attributes.model_path.is_file()
    if config.tracking.name == "Hybrid":
        from shawaf_detection.adapters.hybrid_tracker import (
            hybrid_required_files,
            hybrid_source_dir,
        )

        source = hybrid_source_dir(config.tracking)
        for filename in hybrid_required_files(config.tracking):
            checks[f"hybrid_tracker:{source.name}/{filename}"] = (source / filename).is_file()
        if config.tracking.reid.enabled:
            checks["reid_checkpoint"] = config.tracking.reid.checkpoint.is_file()
            checks["python_module:torchvision"] = importlib.util.find_spec("torchvision") is not None
    else:
        checks["tracking_repository"] = (
            config.tracking.tracking_repository / "mot_pipeline.py"
        ).is_file()
        required_trackers = (
            (config.tracking.name,)
            if config.tracking.name == "CAT"
            else ("ByteTrack", "BoT-SORT", "TrackTrack", "CAT")
        )
        vendored_cat = config.tracking.vendored_package / "mottrk/cat/tracker/cat.py"
        if config.tracking.name == "CAT" and vendored_cat.is_file():
            # An already vendored CAT package is all the runtime needs; the upstream
            # clone is only required to vendor it again.
            checks["tracker_source:CAT"] = True
        else:
            for repository in required_trackers:
                checks[f"tracker_source:{repository}"] = (
                    config.tracking.upstream_repositories / repository
                ).is_dir()
    ready = all(checks.values())
    print(json.dumps({"ready": ready, "checks": checks}, indent=2, sort_keys=True))
    return 0 if ready else 1


def visualize_command(args: argparse.Namespace) -> int:
    from shawaf_detection.visualization import RunVisualization

    visualization = RunVisualization(args.artifact_dir, args.video)
    summary = visualization.render_summary()
    video = visualization.render_video()
    print(json.dumps({"summary_image": str(summary), "annotated_video": str(video)}, indent=2))
    return 0


def compare_command(args: argparse.Namespace) -> int:
    from shawaf_detection.compare import compare_detectors

    config = load_config(args.config)
    report = compare_detectors(
        args.video,
        args.reference or config.model_path,
        args.candidate,
        config.detector,
        config.device,
        max_frames=args.max_frames,
    )
    print(json.dumps(report, indent=2))
    return 0


def run_adapters_command(args: argparse.Namespace) -> int:
    from shawaf_detection.integration.reference import run_video

    config = load_config(args.config)
    if args.camera_id:
        config = config.model_copy(update={"camera_id": args.camera_id})
    generated = RunIdentity.create()
    identity = RunIdentity(
        job_id=_uuid(args.job_id) or generated.job_id,
        video_id=_uuid(args.video_id) or generated.video_id,
        processing_run_id=_uuid(args.run_id) or generated.processing_run_id,
    )
    out = run_video(config, [path.resolve() for path in args.video], identity, media_ref=args.media_ref)
    print(json.dumps({"status": "completed", "processing_run_id": str(identity.processing_run_id),
                      "artifact_dir": str(out)}, indent=2))  # fmt: skip
    return 0


def optimize_command(args: argparse.Namespace) -> int:
    from shawaf_detection.optimize import optimize

    report = optimize(
        args.config,
        args.video,
        args.output,
        engine_dir=args.engine_dir,
        detector_engine=not args.no_detector_engine,
        reid_engine=not args.no_reid_engine,
    )
    printable = {k: v for k, v in report.items() if k not in {"config", "video"}}
    for value in printable.values():
        if isinstance(value, dict):
            value.pop("traceback", None)
    print(json.dumps(printable, indent=2, default=str))
    print(f"config written to {args.output}", file=sys.stderr)
    return 0


def serve_command(args: argparse.Namespace) -> int:
    from shawaf_detection.worker import serve

    serve(
        load_config(args.config),
        host=args.host,
        port=args.port,
        preload=not args.no_preload,
        idle_timeout_s=args.idle_timeout,
    )
    return 0


def build_reid_engine_command(args: argparse.Namespace) -> int:
    from shawaf_detection.reid_engine import build_and_verify

    config = load_config(args.config)
    half = {"fp16": True, "fp32": False, "config": None}[args.precision]
    report = build_and_verify(
        config,
        args.video,
        args.output,
        half=half,
        frames=args.frames,
        min_cosine=args.min_cosine,
    )
    print(json.dumps(report, indent=2))
    return 0


def prepare_annotation_command(args: argparse.Namespace) -> int:
    from shawaf_detection.annotation import cut_clip, tracks_to_mot_rows, write_cvat_draft

    source = args.video.resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    if args.full:
        name = f"{source.stem}_full"
    else:
        name = f"{source.stem}_{int(args.start)}s_{int(args.duration)}s"
    output = (args.output or Path("annotation") / name).resolve()
    output.mkdir(parents=True, exist_ok=True)
    if args.full:
        clip = source  # annotate the original file, no re-encoded copy
        (output / "video.txt").write_text(str(source) + "\n")
        print(f"[1/3] video: {clip} (original, not cut)", file=sys.stderr)
    else:
        clip = cut_clip(source, output / "clip.mp4", args.start, args.duration)
        print(f"[1/3] clip: {clip}", file=sys.stderr)
    if args.run_dir:
        run_dir = args.run_dir.resolve()
        media = json.loads((run_dir / "video.json").read_text())["media_ref"]
        if Path(media).resolve() != clip.resolve():
            raise ValueError(f"{run_dir} ran on {media}, not on {clip}")
        print(f"[2/3] pipeline run (reused): {run_dir}", file=sys.stderr)
    else:
        run_args = argparse.Namespace(
            config=args.config, video=clip, job_id=None, video_id=None, run_id=None
        )
        run_dir = _run_pipeline(run_args).artifact_dir.resolve()
        print(f"[2/3] pipeline run: {run_dir}", file=sys.stderr)
    rows = tracks_to_mot_rows(run_dir, clip)
    draft = write_cvat_draft(rows, output / "cvat_draft.zip")
    print(f"[3/3] CVAT draft: {draft}", file=sys.stderr)
    (output / "run_dir.txt").write_text(str(run_dir) + "\n")
    print(
        json.dumps(
            {
                "clip": str(clip),
                "cvat_draft": str(draft),
                "artifact_dir": str(run_dir),
                "tracks": len({row[1] for row in rows}),
                "next": [
                    f"shawaf-detect review {output}",
                    (
                        f"shawaf-detect evaluate --gt {output / 'ground_truth.zip'} "
                        f"--video {clip} {run_dir}"
                    ),
                ],
            },
            indent=2,
        )
    )
    return 0


def review_command(args: argparse.Namespace) -> int:
    from shawaf_detection.review import build, serve

    if args.rebuild:
        build(args.clip_dir, force=True)
    serve(args.clip_dir, port=args.port, open_browser=not args.no_browser)
    return 0


def evaluate_command(args: argparse.Namespace) -> int:
    from shawaf_detection.annotation import evaluate_runs, format_table

    names = args.names.split(",") if args.names else None
    results = evaluate_runs(args.gt, args.artifact_dirs, args.video, names)
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        print(format_table(results))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="shawaf-detect")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run = subparsers.add_parser("run", help="run the local recorded-video pipeline")
    run.add_argument("--video", required=True, type=Path)
    run.add_argument("--config", type=Path, default=Path("configs/default.yaml"))
    run.add_argument("--job-id")
    run.add_argument("--video-id")
    run.add_argument("--run-id")
    run.add_argument("--camera-id", help="overrides camera_id from the config")
    run.add_argument("--media-ref", help="video.json media_ref, e.g. the object-storage key (default: the local path)")
    run.set_defaults(handler=run_command)

    batch = subparsers.add_parser(
        "run-batch", help="run several videos in one process (models are loaded once)"
    )
    batch.add_argument("videos", nargs="+", type=Path)
    batch.add_argument("--config", type=Path, default=Path("configs/default.yaml"))
    batch.set_defaults(handler=run_batch_command)

    validate = subparsers.add_parser("validate", help="validate an artifact bundle")
    validate.add_argument("artifact_dir", type=Path)
    validate.set_defaults(handler=validate_command)

    schema = subparsers.add_parser("export-schemas", help="export backend-facing JSON Schemas")
    schema.add_argument("--output", type=Path, default=Path("schemas"))
    schema.set_defaults(handler=schema_command)

    doctor = subparsers.add_parser("doctor", help="check local runtime and model prerequisites")
    doctor.add_argument("--config", type=Path, default=Path("configs/default.yaml"))
    doctor.set_defaults(handler=doctor_command)

    visualize = subparsers.add_parser(
        "visualize", help="render a supervisor-friendly image and annotated video"
    )
    visualize.add_argument("artifact_dir", type=Path)
    visualize.add_argument("--video", required=True, type=Path)
    visualize.set_defaults(handler=visualize_command)
    compare = subparsers.add_parser(
        "compare-detections",
        help="check an optimized detector (e.g. best.onnx) against the reference checkpoint",
    )
    compare.add_argument("--video", required=True, type=Path)
    compare.add_argument("--candidate", required=True, type=Path)
    compare.add_argument("--reference", type=Path, help="defaults to model_path in the config")
    compare.add_argument("--config", type=Path, default=Path("configs/default.yaml"))
    compare.add_argument("--max-frames", type=int)
    compare.set_defaults(handler=compare_command)

    adapters = subparsers.add_parser(
        "run-adapters",
        help="reference integration flow: the shared-architecture adapters on a video or its chunks",
    )
    adapters.add_argument("--video", required=True, type=Path, action="append",
                          help="the video, or its sequential chunks in order (repeat --video)")  # fmt: skip
    adapters.add_argument("--config", type=Path, default=Path("configs/default.yaml"))
    adapters.add_argument("--job-id")
    adapters.add_argument("--video-id")
    adapters.add_argument("--run-id")
    adapters.add_argument("--camera-id")
    adapters.add_argument("--media-ref", help="video.json media_ref (object-storage key)")
    adapters.set_defaults(handler=run_adapters_command)

    optimize = subparsers.add_parser(
        "optimize",
        help="on the GPU server: FP16 check + TensorRT engines, writes a config using what passed",
    )
    optimize.add_argument("--video", required=True, type=Path, help="a typical video for the checks")
    optimize.add_argument("--config", type=Path, default=Path("configs/production.yaml"))
    optimize.add_argument("--output", type=Path, default=Path("configs/production.optimized.yaml"))
    optimize.add_argument("--engine-dir", type=Path, default=Path("engines"))
    optimize.add_argument("--no-detector-engine", action="store_true")
    optimize.add_argument("--no-reid-engine", action="store_true")
    optimize.set_defaults(handler=optimize_command)

    worker = subparsers.add_parser(
        "serve",
        help="long-running worker for the backend: models load once, runs arrive over HTTP",
    )
    worker.add_argument("--config", type=Path, default=Path("configs/default.yaml"))
    worker.add_argument("--host", default="127.0.0.1", help="keep it local or on a private network")
    worker.add_argument("--port", type=int, default=8700)
    worker.add_argument("--no-preload", action="store_true", help="load models on the first run")
    worker.add_argument(
        "--idle-timeout",
        type=float,
        default=3600.0,
        help="fail an unfinished run after this many seconds without a new chunk",
    )
    worker.set_defaults(handler=serve_command)

    reid_engine = subparsers.add_parser(
        "build-reid-engine",
        help="build a TensorRT engine for the ReID backbone on this GPU and check it",
    )
    reid_engine.add_argument("--video", required=True, type=Path, help="frames for the check")
    reid_engine.add_argument("--output", type=Path, default=Path("reid/osnet_reid.engine"))
    reid_engine.add_argument("--config", type=Path, default=Path("configs/default.yaml"))
    reid_engine.add_argument(
        "--precision",
        choices=("config", "fp16", "fp32"),
        default="config",
        help="engine precision; config = tracking.reid.half",
    )
    reid_engine.add_argument("--frames", type=int, default=48, help="frames used for the check")
    reid_engine.add_argument("--min-cosine", type=float, default=0.99)
    reid_engine.set_defaults(handler=build_reid_engine_command)

    prepare = subparsers.add_parser(
        "prepare-annotation",
        help="cut a clip, run the pipeline on it and write a CVAT draft to correct",
    )
    prepare.add_argument("--video", required=True, type=Path)
    prepare.add_argument("--start", type=float, default=0.0, help="clip start, seconds")
    prepare.add_argument("--duration", type=float, default=120.0, help="clip length, seconds")
    prepare.add_argument("--config", type=Path, default=Path("configs/default.yaml"))
    prepare.add_argument(
        "--full", action="store_true", help="annotate the whole original video (no clip)"
    )
    prepare.add_argument("--run-dir", type=Path, help="reuse an existing run on this video")
    prepare.add_argument("--output", type=Path, help="default: annotation/<video>_<start>s_<len>s")
    prepare.set_defaults(handler=prepare_annotation_command)

    review = subparsers.add_parser(
        "review", help="fix identities in the browser and export ground truth (no CVAT needed)"
    )
    review.add_argument("clip_dir", type=Path, help="folder made by prepare-annotation")
    review.add_argument("--port", type=int, default=8765)
    review.add_argument("--no-browser", action="store_true")
    review.add_argument("--rebuild", action="store_true", help="recut the photo strips")
    review.set_defaults(handler=review_command)

    evaluate = subparsers.add_parser(
        "evaluate", help="score pipeline runs against ground truth (HOTA, IDF1, ID switches)"
    )
    evaluate.add_argument("--gt", required=True, type=Path, help="CVAT 'MOT 1.1' zip or gt.txt")
    evaluate.add_argument("artifact_dirs", nargs="+", type=Path, help="runs on the same clip")
    evaluate.add_argument("--video", type=Path, help="the clip the runs used (default: from run)")
    evaluate.add_argument("--names", help="comma-separated run names, e.g. reid,motion")
    evaluate.add_argument("--json", action="store_true")
    evaluate.set_defaults(handler=evaluate_command)
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    try:
        raise SystemExit(args.handler(args))
    except (ValidationError, ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


if __name__ == "__main__":
    main()

