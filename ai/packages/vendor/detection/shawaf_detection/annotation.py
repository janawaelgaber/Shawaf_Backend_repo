"""Ground-truth helpers: cut a clip, export pipeline tracks for CVAT, and score runs with TrackEval.

Workflow (see README, "Measuring tracking quality"):

1. ``shawaf-detect prepare-annotation`` cuts a short clip, runs the pipeline on it and writes
   ``cvat_draft.zip`` (MOT 1.1) so the annotator only corrects the tracker's mistakes in CVAT.
2. The corrected annotations are exported from CVAT as "MOT 1.1" (a zip with ``gt/gt.txt``).
3. ``shawaf-detect evaluate`` scores one or more pipeline runs on that clip against the labels
   (HOTA, IDF1, ID switches, MOTA, ...).

MOT frame numbers start at 1 and equal the decoded frame index + 1, which is how CVAT maps
``frame_id`` to its frames on import (``frame = frame_id - 1``) and export.
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

import av

MOT_LABEL = "person"


def cut_clip(video: Path, output: Path, start_s: float, duration_s: float) -> Path:
    """Re-encode ``duration_s`` seconds from ``start_s`` into an H.264 MP4 (frame-accurate cut)."""
    if shutil.which("ffmpeg") is None:
        raise FileNotFoundError("ffmpeg is required to cut a clip (sudo apt install ffmpeg)")
    output.parent.mkdir(parents=True, exist_ok=True)
    command = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-ss", f"{start_s:.3f}", "-i", str(video), "-t", f"{duration_s:.3f}",
        "-map", "0:v:0", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output),
    ]  # fmt: skip
    subprocess.run(command, check=True)
    return output


def frame_timestamps(video: Path) -> list[int]:
    """Presentation timestamp (ms) of every decoded frame, the same values the pipeline records."""
    timestamps = []
    with av.open(str(video)) as container:
        stream = container.streams.video[0]
        stream.thread_type = "AUTO"
        for frame in container.decode(stream):
            timestamps.append(round(float(frame.pts * frame.time_base) * 1000))
    return timestamps


def _video_path(artifact_dir: Path, video: Path | None) -> Path:
    if video is not None:
        return video
    metadata = json.loads((artifact_dir / "video.json").read_text(encoding="utf-8"))
    return Path(metadata["media_ref"])


def load_tracklets(artifact_dir: Path, video: Path | None = None) -> list[list[tuple]]:
    """Pipeline tracklets, each a frame-ordered list of
    ``(frame, x, y, w, h, score, detected)`` in pixels with 1-based MOT frame numbers.

    Tracklets are ordered by first appearance, so list position + 1 is a readable track id.
    ``detected`` is False for boxes the tracker predicted while coasting.
    """
    video = _video_path(artifact_dir, video)
    metadata = json.loads((artifact_dir / "video.json").read_text(encoding="utf-8"))
    width, height = metadata["width"], metadata["height"]
    frame_of = {ms: index + 1 for index, ms in reversed(list(enumerate(frame_timestamps(video))))}
    tracking = json.loads((artifact_dir / "envelopes/tracking.json").read_text(encoding="utf-8"))
    tracklets = []
    for record in tracking["records"]:
        rows = []
        for line in (artifact_dir / record["observations_ref"]).read_text().splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            frame = frame_of.get(item["timestamp_ms"])
            if frame is None:
                raise ValueError(
                    f"timestamp {item['timestamp_ms']} ms is not a frame of {video}; "
                    "pass the exact video the pipeline ran on"
                )
            box = item["bbox"]
            if isinstance(box, dict):  # runs written before bbox became [x1, y1, x2, y2]
                box = [box["x1"], box["y1"], box["x2"], box["y2"]]
            x1, y1, x2, y2 = box
            rows.append(
                (
                    frame,
                    x1 * width,
                    y1 * height,
                    (x2 - x1) * width,
                    (y2 - y1) * height,
                    item["detection_score"],
                    item["observation_source"] == "detected",
                )
            )
        if rows:
            tracklets.append(sorted(rows))
    tracklets.sort(key=lambda rows: rows[0][0])
    return tracklets


def tracks_to_mot_rows(artifact_dir: Path, video: Path | None = None) -> list[tuple]:
    """Pipeline tracklets as MOT rows ``(frame, track_id, x, y, w, h, score)`` in pixels."""
    rows = [
        (frame, track_id, x, y, w, h, score)
        for track_id, tracklet in enumerate(load_tracklets(artifact_dir, video), start=1)
        for frame, x, y, w, h, score, _ in tracklet
    ]
    rows.sort(key=lambda row: (row[0], row[1]))
    return rows


def write_cvat_draft(rows: list[tuple], output: Path) -> Path:
    """MOT 1.1 zip that CVAT imports as one track per id (Actions → Upload annotations)."""
    lines = [
        f"{f},{t},{x:.2f},{y:.2f},{w:.2f},{h:.2f},1,1,1.0" for f, t, x, y, w, h, _ in rows
    ]
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("gt/gt.txt", "\n".join(lines) + "\n")
        archive.writestr("gt/labels.txt", MOT_LABEL + "\n")
    return output


def _read_ground_truth(path: Path) -> str:
    """gt.txt contents from a CVAT "MOT 1.1" export zip or a plain gt.txt file."""
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as archive:
            names = [name for name in archive.namelist() if name.endswith("gt/gt.txt")]
            if not names:
                raise ValueError(f"{path} has no gt/gt.txt; export from CVAT as 'MOT 1.1'")
            labels_name = names[0][: -len("gt.txt")] + "labels.txt"
            labels = (
                archive.read(labels_name).decode().split()
                if labels_name in archive.namelist()
                else [MOT_LABEL]
            )
            text = archive.read(names[0]).decode()
    else:
        text = path.read_text(encoding="utf-8")
        labels = [MOT_LABEL]
    if MOT_LABEL in labels:
        person_class = labels.index(MOT_LABEL) + 1
    elif "pedestrian" in labels:
        person_class = labels.index("pedestrian") + 1
    else:
        person_class = 1
    # TrackEval's MOT evaluation counts class 1 (pedestrian) rows with the "not ignored" flag set.
    out = []
    for line in text.splitlines():
        parts = line.strip().split(",")
        if len(parts) < 6:
            continue
        frame, track = int(float(parts[0])), int(float(parts[1]))
        cls = int(float(parts[7])) if len(parts) > 7 and parts[7] not in ("", "-1") else 1
        if track <= 0 or cls != person_class:
            continue
        visibility = parts[8] if len(parts) > 8 and parts[8] else "1"
        out.append(f"{frame},{track},{','.join(parts[2:6])},1,1,{visibility}")
    if not out:
        raise ValueError(f"no person tracks found in {path}")
    return "\n".join(out) + "\n"


def evaluate_runs(
    ground_truth: Path,
    artifact_dirs: list[Path],
    video: Path | None = None,
    names: list[str] | None = None,
) -> dict[str, dict[str, float]]:
    """HOTA / IDF1 / IDSW / MOTA ... of each run against the labels (TrackEval, IoU 0.5)."""
    try:
        import trackeval
    except ImportError as exc:
        raise ImportError(
            "TrackEval is needed: uv pip install 'git+https://github.com/JonathonLuiten/TrackEval'"
        ) from exc
    names = names or [path.name for path in artifact_dirs]
    if len(names) != len(artifact_dirs) or len(set(names)) != len(names):
        raise ValueError("give one unique name per run")
    gt_text = _read_ground_truth(ground_truth)
    sequence = "clip"
    with tempfile.TemporaryDirectory(prefix="shawaf-eval-") as tmp:
        root = Path(tmp)
        rows_per_run = [tracks_to_mot_rows(path, video) for path in artifact_dirs]
        length = max(
            [int(line.split(",")[0]) for line in gt_text.splitlines()]
            + [row[0] for rows in rows_per_run for row in rows]
        )
        gt_dir = root / "gt" / sequence
        (gt_dir / "gt").mkdir(parents=True)
        (gt_dir / "gt/gt.txt").write_text(gt_text)
        (gt_dir / "seqinfo.ini").write_text(f"[Sequence]\nname={sequence}\nseqLength={length}\n")
        for name, rows in zip(names, rows_per_run, strict=True):
            data = root / "trackers" / name / "data"
            data.mkdir(parents=True)
            (data / f"{sequence}.txt").write_text(
                "".join(
                    f"{f},{t},{x:.2f},{y:.2f},{w:.2f},{h:.2f},{s:.3f},-1,-1,-1\n"
                    for f, t, x, y, w, h, s in rows
                )
            )
        eval_config = trackeval.Evaluator.get_default_eval_config()
        eval_config.update(
            USE_PARALLEL=False, PRINT_RESULTS=False, PRINT_CONFIG=False, TIME_PROGRESS=False,
            OUTPUT_SUMMARY=False, OUTPUT_DETAILED=False, PLOT_CURVES=False,
            DISPLAY_LESS_PROGRESS=True, BREAK_ON_ERROR=True, LOG_ON_ERROR=None,
        )  # fmt: skip
        dataset_config = trackeval.datasets.MotChallenge2DBox.get_default_dataset_config()
        dataset_config.update(
            GT_FOLDER=str(root / "gt"), TRACKERS_FOLDER=str(root / "trackers"),
            OUTPUT_FOLDER=str(root / "out"), TRACKERS_TO_EVAL=names,
            CLASSES_TO_EVAL=["pedestrian"], BENCHMARK="SHAWAF", SPLIT_TO_EVAL="val",
            SKIP_SPLIT_FOL=True, TRACKER_SUB_FOLDER="data", SEQ_INFO={sequence: length},
            PRINT_CONFIG=False, DO_PREPROC=False,
        )  # fmt: skip
        metric_config = {"METRICS": ["HOTA", "CLEAR", "Identity"], "THRESHOLD": 0.5}
        with contextlib.redirect_stdout(io.StringIO()):
            evaluator = trackeval.Evaluator(eval_config)
            metrics = [
                trackeval.metrics.HOTA(metric_config),
                trackeval.metrics.CLEAR(metric_config),
                trackeval.metrics.Identity(metric_config),
            ]
            raw, _ = evaluator.evaluate(
                [trackeval.datasets.MotChallenge2DBox(dataset_config)], metrics
            )
    results = {}
    for name in names:
        r = raw["MotChallenge2DBox"][name]["COMBINED_SEQ"]["pedestrian"]
        results[name] = {
            "HOTA": 100 * float(r["HOTA"]["HOTA"].mean()),
            "AssA": 100 * float(r["HOTA"]["AssA"].mean()),
            "DetA": 100 * float(r["HOTA"]["DetA"].mean()),
            "IDF1": 100 * float(r["Identity"]["IDF1"]),
            "IDSW": int(r["CLEAR"]["IDSW"]),
            "MOTA": 100 * float(r["CLEAR"]["MOTA"]),
            "FP": int(r["CLEAR"]["CLR_FP"]),
            "FN": int(r["CLEAR"]["CLR_FN"]),
        }
    return results


def format_table(results: dict[str, dict[str, float]]) -> str:
    columns = ["HOTA", "AssA", "DetA", "IDF1", "IDSW", "MOTA", "FP", "FN"]
    width = max(len("run"), *(len(name) for name in results))
    lines = [f"{'run':<{width}}  " + "  ".join(f"{c:>7}" for c in columns)]
    for name, values in results.items():
        cells = [
            f"{values[c]:>7d}" if isinstance(values[c], int) else f"{values[c]:>7.2f}"
            for c in columns
        ]
        lines.append(f"{name:<{width}}  " + "  ".join(cells))
    return "\n".join(lines)
