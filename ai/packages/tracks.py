"""SCRUM-140: person tracks for the index package.

Detection, tracking and re-identification stay inside index_video (09-ai-adapter-contract.md §0).
The AI team ships them as two packages that do not call each other:

* vendor/detection + vendor/tracking: ShawafDetection's TrackingAdapter (person detector,
  ShawafHybrid tracker with ReID and offline stitching).
* vendor/nlp: the index, which accepts an optional track provider
  (vendor/nlp/video.py, register_track_provider) and embeds one pooled crop set per track.

This module only connects the two. It does not change either package and adds no field to any
result: tracklet ids are local keys inside one index call, never returned or stored.

The detection and tracking files are not covered by the index manifest (that names the NLP
inventory only), so tracks.artifacts.json pins every one of them, code and weights, by SHA-256.
verify_artifacts() checks it before the index package runs.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sys
import threading
import uuid
from bisect import bisect_left
from pathlib import Path
from types import ModuleType
from typing import Any

from ai.contracts.errors import PackageError

_LOG = logging.getLogger(__name__)

VENDOR_DIR = Path(__file__).resolve().parent / "vendor"
DETECTION_DIR = VENDOR_DIR / "detection"
TRACKING_DIR = VENDOR_DIR / "tracking"
DETECTOR_WEIGHTS = DETECTION_DIR / "best.pt"
REID_WEIGHTS = TRACKING_DIR / "reid" / "03_backbones_R0__OSNet_R0__seed2__model_best.pth"
INVENTORY = Path(__file__).resolve().parent / "tracks.artifacts.json"
VENDOR_PREFIX = "ai/packages/vendor/"
# Both weights must be listed: an inventory that leaves one out does not cover what is loaded.
REQUIRED = (
    VENDOR_PREFIX + "detection/best.pt",
    VENDOR_PREFIX + "tracking/reid/03_backbones_R0__OSNet_R0__seed2__model_best.pth",
)

# A tracked box smaller than this (pixels) cannot be cropped; the index would reject the call.
MIN_BOX_PIXELS = 2

_LOCK = threading.Lock()
_registered = False
_adapter: Any = None
# (vendor dir, inventory, inventory hash) already checked in this process, like the lru_cache
# on the events and NLP inventories. A failed check is never cached.
_verified: set[tuple[str, str, str]] = set()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return "sha256:" + digest.hexdigest()


def verify_artifacts(vendor_dir: Path | None = None, inventory: Path | None = None) -> None:
    """SCRUM-140: the detection and tracking files must match tracks.artifacts.json.

    Every listed file (code and weights) is hashed. A missing or changed file, an inventory that
    leaves out either weight, or an unreadable inventory raises PackageError("PIPELINE_UNAVAILABLE").
    The index call then fails; it never falls back to indexing without tracks.
    """
    root = (vendor_dir or VENDOR_DIR).resolve()
    listing = inventory or INVENTORY
    try:
        key = (str(root), str(listing), _sha256(listing))
        if key in _verified:
            return
        files = json.loads(listing.read_text(encoding="utf-8"))["files"]
        if not isinstance(files, dict) or any(name not in files for name in REQUIRED):
            raise ValueError("the inventory must list both weights")
        for name, digest in files.items():
            if not isinstance(name, str) or not name.startswith(VENDOR_PREFIX):
                raise ValueError(f"{name!r} is not under {VENDOR_PREFIX}")
            path = (root / name[len(VENDOR_PREFIX):]).resolve()
            if not path.is_relative_to(root):
                raise ValueError(f"{name!r} points outside the vendor folder")
            if _sha256(path) != digest:
                raise ValueError(f"{name} does not match its SHA-256")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        _LOG.error("detection/tracking files do not match %s: %s", listing.name, exc)
        raise PackageError(
            "PIPELINE_UNAVAILABLE", "detection or tracking files do not match their SHA-256 inventory"
        ) from exc
    _verified.add(key)


def connect(vendor: Any) -> None:
    """Check the detection and tracking files, then register the track provider on the real
    index package, once per process.

    Anything other than the real vendor.nlp module (a test stand-in, for example) is left alone.
    Raises PackageError("PIPELINE_UNAVAILABLE") if the files do not match their inventory.
    """
    global _registered
    if not isinstance(vendor, ModuleType) or vendor.__name__ != "ai.packages.vendor.nlp":
        return
    with _LOCK:
        verify_artifacts()
        if _registered:
            return
        from ai.packages.vendor.nlp.video import register_track_provider

        register_track_provider(provider)
        _registered = True


def provider(video_path: Path):
    """Track the whole video once, then answer the index's per-sample box requests.

    Tracking starts at the first request, after the index has opened the file and decoded a
    frame, so an unreadable file still fails with the index's own typed error.
    """
    tracked: list = []

    def boxes_at(image, timestamp_ms: int):
        if not tracked:
            from ai.packages.vendor.nlp.errors import IndexFailure

            try:
                tracked.append(_track(Path(video_path)))
            except IndexFailure:
                raise
            except Exception as exc:
                _LOG.exception("tracking failed for %s", video_path)
                raise _failure("TRACKING_FAILED") from exc
        stamps, boxes = tracked[0]
        found = _nearest(stamps, timestamp_ms)
        if found is None:
            return
        width, height = image.size
        for key, (x1, y1, x2, y2) in boxes[found]:
            box = (x1 * width, y1 * height, x2 * width, y2 * height)
            if round(box[2]) - round(box[0]) < MIN_BOX_PIXELS or round(box[3]) - round(box[1]) < MIN_BOX_PIXELS:
                continue
            yield key, box

    return boxes_at


def _failure(code: str) -> Exception:
    from ai.packages.vendor.nlp.errors import IndexFailure

    return IndexFailure(code)


def _import_detection() -> None:
    # ShawafDetection uses absolute imports (shawaf_detection.*); it is vendored unchanged.
    path = str(DETECTION_DIR)
    if path not in sys.path:
        sys.path.insert(0, path)


def _device() -> str:
    import torch

    return "cuda" if torch.cuda.is_available() else "cpu"


def _tracking_adapter():
    """One TrackingAdapter per process, configured like the AI team's run.py."""
    global _adapter
    with _LOCK:
        if _adapter is not None:
            return _adapter
        if not DETECTOR_WEIGHTS.is_file() or not REID_WEIGHTS.is_file():
            raise _failure("MODEL_ARTIFACT_MISSING")
        _import_detection()
        from shawaf_detection.config import load_config
        from shawaf_detection.integration import TrackingAdapter

        device = _device()
        # run.py: configs/gpu.yaml with an NVIDIA GPU, otherwise configs/default.yaml.
        base = load_config(DETECTION_DIR / "configs" / ("gpu.yaml" if device == "cuda" else "default.yaml"))
        tracking = base.tracking.model_copy(
            update={
                "tracking_repository": TRACKING_DIR,
                "reid": base.tracking.reid.model_copy(update={"checkpoint": REID_WEIGHTS}),
            }
        )
        config = base.model_copy(
            update={
                "device": device,
                "model_path": DETECTOR_WEIGHTS,
                "tracking": tracking,
                # Attributes and evidence crops have no place in the index result (SCRUM-50).
                "attributes": base.attributes.model_copy(update={"enabled": False}),
                "evidence": base.evidence.model_copy(update={"enabled": False}),
            }
        )
        adapter = TrackingAdapter()
        adapter.load(config)
        _adapter = adapter
        return adapter


def _track(path: Path) -> tuple[list[int], list[list[tuple[str, tuple[float, float, float, float]]]]]:
    """Run detection + tracking over one file. Returns sorted timestamps and their boxes.

    Timestamps are moved so the first frame is 0 ms, the same base vendor/nlp/video.py uses.
    Only detected boxes are used; boxes the tracker only predicted are left out of the crops.
    """
    adapter = _tracking_adapter()
    _import_detection()
    from shawaf_detection.integration import AdapterContext, ChunkDecoder, FrameBatch

    try:
        decoder = ChunkDecoder(path)
    except Exception:
        _LOG.exception("tracking failed, the detection decoder cannot open %s", path)
        raise _failure("TRACKING_FAILED")
    run_id = uuid.uuid4()
    context = AdapterContext(
        job_id=uuid.uuid4(),
        video_id=run_id,
        processing_run_id=run_id,
        camera_id="index",
        fps=decoder.probe.fps,
        duration_ms=decoder.probe.duration_ms,
    )
    state = None
    first_ms = None
    for frames in decoder.batches():
        if frames and first_ms is None:
            first_ms = frames[0].timestamp_ms
        result = adapter.predict(FrameBatch(run_id, run_id, frames, state), context)
        if result.failed:
            _LOG.error("tracking failed for %s: %s", path, result.envelope["error"]["message"])
            raise _failure("TRACKING_FAILED")
        state = result.tracker_state
    if first_ms is None:
        return [], []
    result = adapter.predict(FrameBatch(run_id, run_id, [], state, is_final_chunk=True), context)
    if result.failed:
        _LOG.error("tracking failed for %s: %s", path, result.envelope["error"]["message"])
        raise _failure("TRACKING_FAILED")

    by_stamp: dict[int, dict[str, tuple[float, float, float, float]]] = {}
    for tracklet_id, observations in result.observations.items():
        for item in observations:
            if item.observation_source.value != "detected":
                continue
            box = item.bbox
            frame = by_stamp.setdefault(item.timestamp_ms - first_ms, {})
            frame.setdefault(tracklet_id, (box.x1, box.y1, box.x2, box.y2))
    stamps = sorted(by_stamp)
    return stamps, [list(by_stamp[stamp].items()) for stamp in stamps]


def _nearest(stamps: list[int], timestamp_ms: int, tolerance_ms: int = 20) -> int | None:
    """Index of the tracked frame closest to timestamp_ms, if one is within tolerance."""
    if not stamps:
        return None
    position = bisect_left(stamps, timestamp_ms)
    best = None
    for index in (position - 1, position):
        if 0 <= index < len(stamps):
            gap = abs(stamps[index] - timestamp_ms)
            if gap <= tolerance_ms and (best is None or gap < abs(stamps[best] - timestamp_ms)):
                best = index
    return best
