"""Real-mode certification of the models inside index_video and search (SCRUM-39, 47, 48, 49, 50).

One real clip goes through index_video and search with PACKAGE_MODE=real, the calls Omar's worker
and Labib's route make. Nothing here changes a vendor package; the check only observes it.

* SCRUM-39  person detection: the tracker found boxes (no silent whole-frame fallback), and a clip
            whose first frame is damaged fails with a typed error.
* SCRUM-47  re-identification: the ReID model was loaded and embedded crops; hits keep four fields.
* SCRUM-48  video embedding: stored vectors carry the text model's space; a mismatch is rejected.
* SCRUM-49  text embedding: a mismatched space returns hits: [] and logs EMBEDDING_SPACE_MISMATCH.
* SCRUM-50  captioning: captions ran, tags are written in the package's SQLite, never in a result.

A temporary index database is used, and any network connection fails the check.

    python -m ai.contracts.check_index_models CLIP [--out-dir ai/contracts/cert]
"""

import argparse
import json
import logging
import os
import socket
import sqlite3
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

VENDOR_DIR = Path(__file__).resolve().parents[1] / "packages" / "vendor"
# The guide asks for a typed error on a bad frame; either decode code from the package qualifies.
DECODE_ERRORS = ("CORRUPT_FRAME", "VIDEO_DECODE_FAILED")
HIT_FIELDS = {"video_id", "match_start_ms", "match_end_ms", "score"}
INDEX_FIELDS = {"status", "error", "video_id"}
MISMATCH_SPACE = "mismatch-test"
QUERY = "a person"
SEARCH_LIMIT = 5


def vendor_config(relative: str) -> dict:
    return json.loads((VENDOR_DIR / relative).read_text(encoding="utf-8"))


def write_corrupt_clip(path: Path, frames: int = 8) -> None:
    """An MPEG-4 Part 2 clip whose first frame is damaged.

    The first frame is the damaged one so the index's own decoder meets it before tracking starts.
    MPEG-4 flags the damaged frame as corrupt (CORRUPT_FRAME). FFV1 was tried first: it conceals
    damage in the middle of a frame and decodes on without reporting it.
    """
    import av
    import numpy as np
    from PIL import Image

    first = None
    rng = np.random.default_rng(0)
    with av.open(str(path), "w", format="avi") as output:
        stream = output.add_stream("mpeg4", rate=4)
        stream.width, stream.height, stream.pix_fmt = 320, 240, "yuv420p"
        for _ in range(frames):
            picture = Image.fromarray(rng.integers(0, 256, (240, 320, 3), dtype=np.uint8))
            for packet in stream.encode(av.VideoFrame.from_image(picture)):
                if first is None:
                    first = bytes(packet)
                output.mux(packet)
        for packet in stream.encode():
            if first is None:
                first = bytes(packet)
            output.mux(packet)
    data = bytearray(path.read_bytes())
    start = data.find(first) if first else -1
    if first is None or len(first) < 64 or start < 0 or data.find(first, start + 1) >= 0:
        raise RuntimeError("could not locate the first frame in the fixture")
    # Damage the middle half of the packet; its header stays, so it is still read as a frame.
    for i in range(start + len(first) // 4, start + 3 * len(first) // 4):
        data[i] ^= 0xFF
    path.write_bytes(bytes(data))


def _read_only(db: Path) -> sqlite3.Connection:
    return sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True)


def tag_report(db: Path, video_id: str) -> dict:
    """What captioning wrote for one video in the package's own SQLite store."""
    con = _read_only(db)
    try:
        rows = [row[0] for row in con.execute("SELECT tags FROM moments WHERE video_id=?", (video_id,))]
    finally:
        con.close()
    tags = [json.loads(row) for row in rows]
    return {
        "moments": len(rows),
        "all_lists": all(isinstance(t, list) and all(isinstance(x, str) for x in t) for t in tags),
        "with_tags": sum(1 for t in tags if t),
        "distinct_tags": sorted({x for t in tags if isinstance(t, list) for x in t}),
    }


def stored_space(db: Path, video_id: str) -> str | None:
    con = _read_only(db)
    try:
        row = con.execute("SELECT space FROM videos WHERE video_id=?", (video_id,)).fetchone()
    finally:
        con.close()
    return row[0] if row else None


def set_space(db: Path, video_id: str, space: str) -> None:
    """Simulate a vector written by another embedding model (temporary database only)."""
    con = sqlite3.connect(db)
    try:
        with con:
            con.execute("UPDATE videos SET space=? WHERE video_id=?", (space, video_id))
    finally:
        con.close()


def find_reid_embedders(models: dict) -> list:
    """The ReID networks in the detection package's process-wide model cache."""
    return [m for m in models.values() if type(m).__name__ == "ReIDEmbedder" and hasattr(m, "n_calls")]


def count_boxes(tracked: list, width: int, height: int, min_pixels: int) -> tuple[int, int]:
    """(frames with at least one usable box, usable boxes) from tracks._track's answer."""
    if not tracked:
        return 0, 0
    _, frames = tracked[0]
    frames_with_boxes = boxes = 0
    for frame in frames:
        usable = [
            box for _, box in frame
            if round(box[2] * width) - round(box[0] * width) >= min_pixels
            and round(box[3] * height) - round(box[1] * height) >= min_pixels
        ]
        boxes += len(usable)
        frames_with_boxes += bool(usable)
    return frames_with_boxes, boxes


def build_records(f: dict) -> dict:
    """Each ticket's check record in the guide's exact shape, from what the run observed."""
    completed = f["index_status"] == "completed" and f["index_fields_ok"]
    hits_ok = f["control_hits"] > 0 and f["hit_fields_ok"]
    return {
        "scrum-39-person-detection": {
            "package": "index",
            "model": "person_detection",
            "version": f["detection_version"],
            "passed": completed and f["frames_with_boxes"] > 0
            and f["corrupt_status"] == "failed" and f["corrupt_error"] in DECODE_ERRORS,
        },
        "scrum-47-reid": {
            "package": "index+search",
            "model": "reid",
            "version": f["reid_version"],
            "passed": completed and hits_ok and f["reid_loaded"] and f["reid_calls"] > 0 and f["reid_crops"] > 0,
        },
        "scrum-48-video-embedding": {
            "package": "index",
            "embedding_space": f["embedding_space"],
            "passed": completed and f["stored_space"] == f["embedding_space"]
            and f["control_hits"] > 0 and f["mismatch_hits"] == [],
        },
        "scrum-50-captioning": {
            "package": "index",
            "model": "captioning",
            "version": f["captioning_version"],
            "passed": completed and hits_ok and f["caption_calls"] > 0 and f["tags"]["all_lists"]
            and f["tags"]["with_tags"] > 0 and not f["tags_leaked"],
        },
    }


class _Collect(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.messages: list[str] = []

    def emit(self, record):
        self.messages.append(record.getMessage())


def _clip_info(clip: Path) -> dict:
    import av

    with av.open(str(clip)) as container:
        stream = container.streams.video[0]
        return {"width": stream.width, "height": stream.height, "frames": stream.frames,
                "fps": round(float(stream.average_rate), 3) if stream.average_rate else None}


def _run(clip: Path, root: Path) -> dict:
    import torch

    from ai.packages import tracks
    from ai.packages.index import index_video
    from ai.packages.search import search
    from ai.packages.vendor.nlp import encoder as nlp_encoder

    db = Path(os.environ["SHAWAF_NLP_DB"])
    video, org, cam = (str(uuid4()) for _ in range(3))
    info = _clip_info(clip)

    # SCRUM-39: a damaged first frame is a typed failure, not a crash and not a completed video.
    corrupt = root / "corrupt.avi"
    write_corrupt_clip(corrupt)
    corrupt_result = index_video(str(corrupt), str(uuid4()), org, cam).model_dump(mode="json")

    tracked: list = []
    real_track = tracks._track

    def spy_track(path):
        answer = real_track(path)
        tracked.append(answer)
        return answer

    caption_calls: list[int] = []
    real_captions = nlp_encoder.Encoder.captions

    def spy_captions(self, vector):
        caption_calls.append(1)
        return real_captions(self, vector)

    with patch.object(tracks, "_track", spy_track), patch.object(nlp_encoder.Encoder, "captions", spy_captions):
        before = time.perf_counter()
        result = index_video(str(clip), video, org, cam).model_dump(mode="json")
        index_ms = round(1000 * (time.perf_counter() - before), 1)
    frames_with_boxes, boxes = count_boxes(tracked, info["width"], info["height"], tracks.MIN_BOX_PIXELS)

    # SCRUM-47: the ReID network sits in the detection package's model cache with its own counters.
    embedders: list = []
    producer = None
    if tracks._adapter is not None:
        from shawaf_detection import model_cache

        embedders = find_reid_embedders(model_cache._models)
        try:
            producer = tracks._adapter._producer().model_version
        except Exception:
            producer = None

    before = time.perf_counter()
    control = search(QUERY, [video], None, True, SEARCH_LIMIT).model_dump(mode="json")
    search_ms = round(1000 * (time.perf_counter() - before), 1)
    hits = control["hits"]
    hit_fields_ok = all(
        set(hit) == HIT_FIELDS and hit["video_id"] == video and 0 <= hit["match_start_ms"] < hit["match_end_ms"]
        for hit in hits
    )
    tags = tag_report(db, video) if result["status"] == "completed" else {
        "moments": 0, "all_lists": False, "with_tags": 0, "distinct_tags": []}
    answers = json.dumps([result, control])
    tags_leaked = "tags" in answers or any(tag in answers for tag in tags["distinct_tags"])
    space = stored_space(db, video) if result["status"] == "completed" else None

    # SCRUM-48/49: vectors from another space are an error, never a hit.
    mismatch_hits = None
    logged: list[str] = []
    if space is not None:
        set_space(db, video, MISMATCH_SPACE)
        handler = _Collect()
        logger = logging.getLogger("ai.packages.search")
        logger.addHandler(handler)
        try:
            mismatch_hits = search(QUERY, [video], None, True, SEARCH_LIMIT).model_dump(mode="json")["hits"]
        finally:
            logger.removeHandler(handler)
        logged = handler.messages
    mismatch_logged = any("EMBEDDING_SPACE_MISMATCH" in message for message in logged)

    nlp = vendor_config("nlp/config.json")
    facts = {
        "index_status": result["status"],
        "index_fields_ok": set(result) == INDEX_FIELDS and result["video_id"] == video,
        "frames_with_boxes": frames_with_boxes,
        "corrupt_status": corrupt_result["status"],
        "corrupt_error": corrupt_result["error"],
        "detection_version": vendor_config("detection/config.json")["version"],
        "reid_version": vendor_config("tracking/config.json")["version"],
        "reid_loaded": bool(embedders),
        "reid_calls": sum(e.n_calls for e in embedders),
        "reid_crops": sum(e.n_crops for e in embedders),
        "control_hits": len(hits),
        "hit_fields_ok": hit_fields_ok,
        "embedding_space": nlp_encoder.SPACE,
        "stored_space": space,
        "mismatch_hits": mismatch_hits,
        "captioning_version": nlp["model_revision"],
        "caption_calls": len(caption_calls),
        "tags": tags,
        "tags_leaked": tags_leaked,
    }
    records = build_records(facts)
    run = {
        "clip": clip.name,
        "clip_frames": info["frames"],
        "clip_fps": info["fps"],
        "clip_size": [info["width"], info["height"]],
        "package_mode": "real",
        "device": "cuda" if torch.cuda.is_available() else "cpu",
        "date_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "index_call_ms": index_ms,
    }
    return {
        "scrum-39-person-detection": {
            "record": records["scrum-39-person-detection"],
            "index_result": corrupt_result,
            "run": {**run, "corrupt_fixture": "synthetic MPEG-4 Part 2 AVI, middle of the first frame damaged",
                    "corrupt_error_returned": corrupt_result["error"], "clip_index_result": result,
                    "tracked_frames": len(tracked[0][0]) if tracked else 0,
                    "frames_with_boxes": frames_with_boxes, "boxes": boxes},
        },
        "scrum-47-reid": {
            "record": records["scrum-47-reid"],
            "run": {**run, "tracker_model_version": producer, "reid_loaded": facts["reid_loaded"],
                    "reid_calls": facts["reid_calls"], "reid_crops": facts["reid_crops"],
                    "identity_reference": None, "query": QUERY, "hits": hits,
                    "hit_fields_ok": hit_fields_ok},
        },
        "scrum-48-video-embedding": {
            "record": records["scrum-48-video-embedding"],
            "index_result": result,
            "run": {**run, "stored_space": space, "control_hit_count": len(hits),
                    "mismatch_hits": mismatch_hits},
        },
        "scrum-49-text-embedding": {
            "record": {"hits": mismatch_hits},
            "run": {**run, "query": QUERY, "include_tentative": True, "identity_reference": None,
                    "control_hit_count": len(hits), "search_call_ms": search_ms,
                    "stored_space_set_to": MISMATCH_SPACE, "logged": logged,
                    "passed": mismatch_hits == [] and mismatch_logged and len(hits) > 0},
        },
        "scrum-50-captioning": {
            "record": records["scrum-50-captioning"],
            "run": {**run, "caption_calls": len(caption_calls), "tags": tags, "tags_leaked": tags_leaked},
        },
    }


def passed(cert: dict) -> bool:
    record = cert["record"]
    return bool(record["passed"]) if "passed" in record else bool(cert["run"]["passed"])


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("clip", help="a real clip with people in it")
    parser.add_argument("--out-dir", help="write one <ticket>.json per check here")
    args = parser.parse_args(argv)
    clip = Path(args.clip).resolve()
    if not clip.is_file():
        parser.error("clip not found")

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        root = Path(name)
        env = dict(PACKAGE_MODE="real", SHAWAF_NLP_DB=str(root / "index.sqlite3"),
                   HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", YOLO_OFFLINE="1")
        with patch.dict(os.environ, env), patch.object(
                socket.socket, "connect", side_effect=AssertionError("Network request")):
            certs = _run(clip, root)

    if args.out_dir:
        out = Path(args.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        for name, cert in certs.items():
            (out / f"{name}.json").write_text(json.dumps(cert, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({name: passed(cert) for name, cert in certs.items()}, indent=2))
    return 0 if all(passed(cert) for cert in certs.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
