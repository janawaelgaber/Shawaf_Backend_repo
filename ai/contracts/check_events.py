"""Registry check and one real labelled clip through detect_events (SCRUM-51 to SCRUM-55).

Adapted from the AI team's ai/contracts/check_events.py (Event-detection-Benchmarking, branch
back-end, 315349b) so it runs against our detect_events, which returns a DetectionList model.
Changes: our registry also has `vocabulary`, the labels come from ai.contracts.packages.LiveLabel,
check_detection takes a UUID, and the window reader from their tools/demo_events.py is inlined.

The package also returns candidates below the registry thresholds (fire from 0.40). The pass rule
applies each label's registry min_score, as the live worker does; the saved detections stay raw.

    PACKAGE_MODE=real python -m ai.contracts.check_events clip.mp4 --expect fight [--out FILE]
"""

import argparse
import json
import math
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

TICKETS = {
    "fight": "SCRUM-51",
    "fall": "SCRUM-52",
    "crowd_formation": "SCRUM-53",
    "fire": "SCRUM-54",
    "running": "SCRUM-55",
    "other": "SCRUM-51 to SCRUM-55, no-event control",
}
EVENTS_CONFIG = Path(__file__).resolve().parents[1] / "packages" / "vendor" / "events" / "config.json"

EXPECTED = {
    "fight": (0.70, 1000, 60),
    "fall": (0.65, 500, 60),
    "running": (0.70, 1000, 30),
    "crowd_formation": (0.60, 3000, 120),
    "fire": (0.60, 1000, 300),
}


def check_registry():
    import yaml

    from ai.contracts.packages import LiveLabel

    path = Path(__file__).resolve().parents[1] / "registry" / "live_events.v1.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf8"))
    expected = [dict(name=k, min_score=s, min_duration_ms=m, cooldown_s=c) for k, (s, m, c) in EXPECTED.items()]
    if data.get("labels") != expected or set(EXPECTED) != {label.value for label in LiveLabel}:
        raise ValueError("Unexpected registry defaults or fields")


def parse_crop(text):
    """'X,Y,W,H' in source pixels -> (x, y, w, h)."""
    try:
        x, y, w, h = (int(part) for part in text.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError("crop must be X,Y,W,H in pixels")
    if x < 0 or y < 0 or w <= 0 or h <= 0:
        raise argparse.ArgumentTypeError("crop must be X,Y,W,H with W and H above 0")
    return x, y, w, h


def window(video, seconds=2.0, start=0, count=None, max_side=None, crop=None):
    """One ordered window of {frame_index, image} BGR frames, as the AI team's demo reads it.

    crop, when set, is (x, y, w, h) in source pixels and is applied first, for clips with black
    bars such as phone screen recordings.
    max_side, when set, shrinks each frame as it is read so its long side is at most max_side.
    It is for large clips (4K) whose full window would not fit in memory. The largest input any
    event model uses is the fire model's 640 px letterbox, so 640 keeps everything the models see.
    """
    import cv2

    if start < 0 or not math.isfinite(seconds) or seconds <= 0 or (count is not None and count <= 0):
        raise ValueError("Invalid window settings")
    if max_side is not None and max_side <= 0:
        raise ValueError("Invalid max side")
    cap = cv2.VideoCapture(str(video))
    try:
        if not cap.isOpened():
            raise OSError("Video could not be opened")
        fps = cap.get(cv2.CAP_PROP_FPS)
        if not count and (not math.isfinite(fps) or fps <= 0):
            raise ValueError("Unknown frame rate. Provide --window-frames.")
        length = count or max(1, round(fps * seconds))
        for _ in range(start):
            if not cap.grab():
                raise ValueError("Start frame is past the end of the file")
        frames = []
        for index in range(start, start + length):
            ok, image = cap.read()
            if not ok:
                break
            if crop is not None:
                x, y, w, h = crop
                if x + w > image.shape[1] or y + h > image.shape[0]:
                    raise ValueError("Crop is outside the frame")
                image = image[y:y + h, x:x + w]
            height, width = image.shape[:2]
            if max_side is not None and max(width, height) > max_side:
                scale = max_side / max(width, height)
                size = (max(1, round(width * scale)), max(1, round(height * scale)))
                image = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
            frames.append({"frame_index": index, "image": image})
        if not frames:
            raise ValueError("No decodable frames at this position")
        return frames
    finally:
        cap.release()


def clip_info(video):
    """(fps or None, [width, height]) of the clip as stored."""
    import cv2

    cap = cv2.VideoCapture(str(video))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        size = [int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))]
    finally:
        cap.release()
    return (round(fps, 3) if math.isfinite(fps) and fps > 0 else None), size


def validate_answer(answer, camera_id, frames):
    """The raw body, unfiltered. Raises ValueError if any detection breaks the contract."""
    from ai.pipeline.validation import check_detection

    body = answer.model_dump(mode="json")
    if set(body) != {"detections"} or not isinstance(body["detections"], list):
        raise ValueError("Invalid response envelope")
    allowed = {f["frame_index"] for f in frames}
    for d in body["detections"]:
        if check_detection(d, camera_id) is None or d["frame_index"] not in allowed:
            raise ValueError("Invalid event or source index")
    return body


def above_min_score(body):
    """Labels the live worker would keep: score at or above the label's registry min_score."""
    from ai.registry.loader import get_label

    return [d["label"] for d in body["detections"] if d["score"] >= get_label(d["label"]).min_score]


def check_answer(answer, camera_id, frames, expected):
    """Returns (raw body, kept labels). Raises ValueError unless exactly the expected label is kept."""
    body = validate_answer(answer, camera_id, frames)
    kept = above_min_score(body)
    if kept != ([] if expected == "other" else [expected]):
        raw = [(d["label"], d["score"]) for d in body["detections"]]
        raise ValueError(f"Expected {expected} at or above min_score but kept {kept} (raw {raw})")
    return body, kept


def diagnose(call):
    """Run call() once and record what each events model said, without changing the package.

    Events 2.1.0 returns at most one row per window, and a fire score at or above 0.60 takes
    priority over an action. This wraps the vendor's own action decision and fire scorer to show
    whether a returned fire replaced an action, or came with no action at all.
    """
    from unittest.mock import patch

    from ai.packages.vendor import events as vendor

    seen = {"action_head": [], "fire_samples": [], "fire_calls": 0}
    real_decision = vendor._decision

    def spy_decision(other, logits, cfg):
        result = real_decision(other, logits, cfg)
        seen["action_head"].append({
            "other_probability": round(float(other), 6),
            "action": None if result is None else {"label": result[0], "score": round(float(result[1]), 6)},
        })
        return result

    if hasattr(vendor, "_fire_scores"):
        # Events 2.1.0: the fire model scores every window; one [fire, smoke] pair per sample.
        target, name, real_fire = vendor, "_fire_scores", vendor._fire_scores

        def spy_fire(images):
            seen["fire_calls"] += 1
            scores = real_fire(images)
            seen["fire_samples"].extend([round(float(v), 6) for v in pair] for pair in scores)
            return scores

        seen["fire_sample_order"] = "[fire, smoke] per sampled frame"
    else:
        # Events 2.0.0: the fire model runs only when there is no action, and returns its best.
        target, name, real_fire = vendor._fire, "best_fire", vendor._fire.best_fire

        def spy_fire(*args, **kwargs):
            seen["fire_calls"] += 1
            best = real_fire(*args, **kwargs)
            if best is not None:
                seen["fire_samples"].append([round(float(best[0]), 6)])
            return best

        seen["fire_sample_order"] = "best fire or smoke score above 0.40, if any"

    with patch.object(vendor, "_decision", spy_decision), patch.object(target, name, spy_fire):
        answer = call()
    seen["fire_peak"] = max((max(pair) for pair in seen["fire_samples"]), default=None)
    return answer, seen


def build_record(body, expected):
    """The guide's output: the detection list, and the label's registry entry."""
    from ai.registry.loader import get_label

    record = {"detection_list": body}
    if expected != "other":
        record["registry_entry"] = get_label(expected).model_dump()
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("video")
    parser.add_argument("--expect", choices=tuple(EXPECTED) + ("other",), required=True)
    parser.add_argument("--camera-id", default=str(uuid.uuid4()))
    parser.add_argument("--start-frame", type=int, default=0)
    parser.add_argument("--out", help="write {record, run} as JSON to this file")
    parser.add_argument("--max-side", type=int, help="shrink frames as read so the long side is at most this")
    parser.add_argument("--crop", type=parse_crop, help="X,Y,W,H in source pixels, applied before --max-side")
    parser.add_argument("--clip-note", help="free text saved in the run block, e.g. which version of a clip")
    parser.add_argument("--diagnose", action="store_true",
                        help="also record what the action head and the fire model each said")
    size = parser.add_mutually_exclusive_group()
    size.add_argument("--seconds", type=float, default=2.0)
    size.add_argument("--window-frames", type=int)
    args = parser.parse_args()

    check_registry()
    if os.environ.get("PACKAGE_MODE") != "real":
        parser.error("Fixture checks require PACKAGE_MODE=real")
    from ai.packages.vendor.events import UNSUPPORTED_LABELS

    if args.expect in UNSUPPORTED_LABELS:
        parser.error(f"{args.expect} is registered but has no model in this release")

    import torch

    from ai.packages.events import detect_events

    camera_id = uuid.UUID(args.camera_id)
    frames = window(args.video, args.seconds, args.start_frame, args.window_frames, args.max_side, args.crop)
    if args.diagnose:
        answer, diagnostics = diagnose(lambda: detect_events(camera_id, frames))
    else:
        answer, diagnostics = detect_events(camera_id, frames), None
    body = validate_answer(answer, camera_id, frames)
    kept = above_min_score(body)
    ok = kept == ([] if args.expect == "other" else [args.expect])

    config = json.loads(EVENTS_CONFIG.read_text(encoding="utf-8"))
    profile = os.environ.get("EVENTS_MODEL", config["default_profile"])
    fps, clip_size = clip_info(args.video)
    fed_size = [int(frames[0]["image"].shape[1]), int(frames[0]["image"].shape[0])]
    cropped_size = [args.crop[2], args.crop[3]] if args.crop else clip_size
    run = {
        "ticket": TICKETS[args.expect],
        "clip": Path(args.video).name,
        **({"clip_note": args.clip_note} if args.clip_note else {}),
        "expect": args.expect,
        "camera_id": str(camera_id),
        "start_frame": frames[0]["frame_index"],
        "end_frame": frames[-1]["frame_index"],
        "frame_count": len(frames),
        "clip_fps": fps,
        "clip_size": clip_size,
        "crop": (
            {"x": args.crop[0], "y": args.crop[1], "width": args.crop[2], "height": args.crop[3],
             "why": "black bars removed, video area only"}
            if args.crop else None
        ),
        "frame_size_fed": fed_size,
        "resized": fed_size != cropped_size,
        "resize": f"cv2.INTER_AREA, long side capped at {args.max_side}" if fed_size != cropped_size else None,
        "window_seconds": round(len(frames) / fps, 3) if fps else None,
        "events_package_version": config["version"],
        "events_profile": profile,
        "events_model_version": config["profiles"][profile]["model_version"],
        "fire_model_version": config["fire"]["model_version"],
        "device": "cuda" if torch.cuda.is_available() else "cpu",
        "date_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "kept_after_min_score": kept,
        "passed": ok,
        **({"diagnostics": diagnostics} if diagnostics is not None else {}),
    }
    result = {"record": build_record(body, args.expect), "run": run}
    text = json.dumps(result, indent=2, allow_nan=False)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    print(text)
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
