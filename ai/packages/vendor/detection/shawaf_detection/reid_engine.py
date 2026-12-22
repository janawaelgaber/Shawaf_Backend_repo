"""Build a TensorRT engine for the ReID backbone and check it against the PyTorch checkpoint.

The engine is built on this GPU (engines only run on the GPU model and TensorRT version they were
built with). The check embeds the people the detector finds on real frames of a video with both
the engine and the FP32 PyTorch reference, and compares the features by cosine similarity. It
also times the engine against the PyTorch embedder the configuration would otherwise use.
"""

from __future__ import annotations

import time
from pathlib import Path
from uuid import UUID

import numpy as np

from shawaf_detection.adapters.decoder import PyAVVideoDecoder
from shawaf_detection.adapters.hybrid_tracker import REID_GRAPH_BUCKETS, load_reid_embedder_module
from shawaf_detection.adapters.ultralytics_detector import UltralyticsPersonDetector
from shawaf_detection.config import PipelineConfig

# Minimum per-person cosine similarity between engine and FP32 reference features to accept it.
DEFAULT_MIN_COSINE = 0.99


def _frames_and_boxes(config: PipelineConfig, video: Path, frames: int, every: int):
    """Decoded frames (every ``every``-th, ``frames`` of them) with detector boxes in pixels."""
    decoder = PyAVVideoDecoder(video)
    detector = UltralyticsPersonDetector(config.model_path, config.detector, config.device, UUID(int=0))
    detector.load()
    selected = []
    try:
        for frame in decoder.frames(every):
            selected.append(frame)
            if len(selected) >= frames:
                break
    finally:
        decoder.close()
    records = []
    batch = config.detector.batch_size
    for start in range(0, len(selected), batch):
        records.extend(detector.predict(selected[start : start + batch]))
    detector.close()
    out = []
    for frame, frame_records in zip(selected, records, strict=True):
        if not frame_records:
            continue
        h, w = frame.image.shape[:2]
        boxes = np.asarray(
            [[r.bbox.x1 * w, r.bbox.y1 * h, r.bbox.x2 * w, r.bbox.y2 * h] for r in frame_records],
            dtype=np.float32,
        )
        out.append((frame.image, boxes))
    return out


def _time_ms(embedder, samples, repeats: int = 2) -> float:
    """Mean milliseconds per frame of embed() over the samples (first pass is warm-up)."""
    for image, boxes in samples[:3]:
        embedder.embed(image, boxes)
    best = float("inf")
    for _ in range(repeats):
        started = time.perf_counter()
        for image, boxes in samples:
            embedder.embed(image, boxes)
        best = min(best, time.perf_counter() - started)
    return 1000 * best / max(1, len(samples))


def build_and_verify(
    config: PipelineConfig,
    video: Path,
    output: Path,
    half: bool | None = None,
    frames: int = 48,
    every: int = 3,
    min_cosine: float = DEFAULT_MIN_COSINE,
) -> dict:
    reid = config.tracking.reid
    device = reid.device or config.device
    if not str(device).startswith("cuda"):
        raise ValueError(f"a TensorRT engine needs a CUDA device, the ReID device is {device}")
    half = reid.half if half is None else half
    module, preprocessing = load_reid_embedder_module(config.tracking)
    size = tuple(preprocessing.get("size", (256, 128)))
    build = module.build_trt_engine(str(reid.checkpoint), str(output), size=size, half=half, device=device)

    samples = _frames_and_boxes(config, video, frames, every)
    if not samples:
        raise ValueError(f"the detector found nobody in the first frames of {video}")
    reference = module.ReIDEmbedder(
        str(reid.checkpoint), device=device, half=False, graphs=False, **preprocessing
    )
    candidate = module.ReIDEmbedder(
        str(reid.checkpoint), device=device, engine=str(output), **preprocessing
    )
    cosines = np.concatenate(
        [
            (reference.embed(image, boxes) * candidate.embed(image, boxes)).sum(1)
            for image, boxes in samples
        ]
    )
    cosines = np.nan_to_num(cosines, nan=-1.0)
    # what the pipeline would use without the engine (configured precision, CUDA graphs)
    current = module.ReIDEmbedder(
        str(reid.checkpoint),
        device=device,
        half=reid.half,
        graphs=reid.cuda_graphs,
        buckets=REID_GRAPH_BUCKETS,
        **preprocessing,
    )
    pytorch_ms = _time_ms(current, samples)
    engine_ms = _time_ms(candidate, samples)
    passed = bool(cosines.min() >= min_cosine)
    return {
        "engine": str(output),
        "build": build,
        "frames": len(samples),
        "crops": int(len(cosines)),
        "cosine": {
            "min": round(float(cosines.min()), 5),
            "p01": round(float(np.percentile(cosines, 1)), 5),
            "mean": round(float(cosines.mean()), 5),
            "required_min": min_cosine,
        },
        "ms_per_frame": {
            "pytorch": round(pytorch_ms, 2),
            "tensorrt": round(engine_ms, 2),
            "crops_per_frame": round(len(cosines) / len(samples), 1),
        },
        "speedup": round(pytorch_ms / engine_ms, 2) if engine_ms else None,
        "passed": passed,
    }
