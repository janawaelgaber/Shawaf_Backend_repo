"""Check that an optimized detector (ONNX, TensorRT, ...) matches the reference checkpoint.

Both models run through the same adapter on the same decoded frames. Boxes are matched one to one
per frame (Hungarian on IoU), and the report states how many match, how closely, and which
confident detections only one model found.
"""

from __future__ import annotations

import time
from pathlib import Path
from uuid import UUID

import numpy as np
from scipy.optimize import linear_sum_assignment

from shawaf_detection.adapters.decoder import PyAVVideoDecoder
from shawaf_detection.adapters.ultralytics_detector import UltralyticsPersonDetector
from shawaf_detection.config import DetectorConfig
from shawaf_detection.contracts import DetectionRecord

MATCH_IOU = 0.5
CONFIDENT = 0.5


def _boxes(records: list[DetectionRecord]) -> tuple[np.ndarray, np.ndarray]:
    boxes = np.asarray(
        [[r.bbox.x1, r.bbox.y1, r.bbox.x2, r.bbox.y2] for r in records], dtype=np.float64
    ).reshape(-1, 4)
    scores = np.asarray([r.detection_score for r in records], dtype=np.float64)
    return boxes, scores


def _iou_matrix(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    if not len(a) or not len(b):
        return np.zeros((len(a), len(b)))
    x1 = np.maximum(a[:, None, 0], b[None, :, 0])
    y1 = np.maximum(a[:, None, 1], b[None, :, 1])
    x2 = np.minimum(a[:, None, 2], b[None, :, 2])
    y2 = np.minimum(a[:, None, 3], b[None, :, 3])
    inter = np.clip(x2 - x1, 0, None) * np.clip(y2 - y1, 0, None)
    area_a = (a[:, 2] - a[:, 0]) * (a[:, 3] - a[:, 1])
    area_b = (b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1])
    return inter / np.maximum(area_a[:, None] + area_b[None, :] - inter, 1e-12)


def compare_detectors(
    video: Path,
    reference: Path,
    candidate: Path,
    config: DetectorConfig,
    device: str,
    max_frames: int | None = None,
) -> dict:
    run_id = UUID(int=0)
    detectors = {
        "reference": UltralyticsPersonDetector(reference, config, device, run_id),
        "candidate": UltralyticsPersonDetector(candidate, config, device, run_id),
    }
    for detector in detectors.values():
        detector.load()
        # Warm-up so one-time initialization is not counted as inference time.
        warm = PyAVVideoDecoder(video)
        detector.predict([next(iter(warm.frames()))])
        warm.close()

    seconds = {name: 0.0 for name in detectors}
    totals = {"reference_boxes": 0, "candidate_boxes": 0, "matched": 0}
    ious: list[float] = []
    score_diffs: list[float] = []
    corner_diffs_px: list[float] = []
    confident_only = {"reference": 0, "candidate": 0}
    frames_seen = 0
    decoder = PyAVVideoDecoder(video)
    width = height = 0
    batch = []

    def process(frames) -> None:
        nonlocal frames_seen
        outputs = {}
        for name, detector in detectors.items():
            started = time.perf_counter()
            outputs[name] = detector.predict(frames)
            seconds[name] += time.perf_counter() - started
        for ref_records, cand_records in zip(
            outputs["reference"], outputs["candidate"], strict=True
        ):
            ref_boxes, ref_scores = _boxes(ref_records)
            cand_boxes, cand_scores = _boxes(cand_records)
            totals["reference_boxes"] += len(ref_boxes)
            totals["candidate_boxes"] += len(cand_boxes)
            iou = _iou_matrix(ref_boxes, cand_boxes)
            matched_ref: set[int] = set()
            matched_cand: set[int] = set()
            if iou.size:
                rows, cols = linear_sum_assignment(-iou)
                for row, col in zip(rows, cols, strict=True):
                    if iou[row, col] < MATCH_IOU:
                        continue
                    matched_ref.add(row)
                    matched_cand.add(col)
                    ious.append(float(iou[row, col]))
                    score_diffs.append(abs(float(ref_scores[row] - cand_scores[col])))
                    scale = np.asarray([width, height, width, height])
                    corner_diffs_px.append(
                        float(np.abs((ref_boxes[row] - cand_boxes[col]) * scale).max())
                    )
            totals["matched"] += len(matched_ref)
            confident_only["reference"] += sum(
                1 for i, s in enumerate(ref_scores) if i not in matched_ref and s >= CONFIDENT
            )
            confident_only["candidate"] += sum(
                1 for i, s in enumerate(cand_scores) if i not in matched_cand and s >= CONFIDENT
            )
        frames_seen += len(frames)

    try:
        for frame in decoder.frames(config.sample_every_n_frames):
            width, height = frame.width, frame.height
            batch.append(frame)
            if len(batch) >= config.batch_size:
                process(batch)
                batch = []
            if max_frames is not None and frames_seen + len(batch) >= max_frames:
                break
        if batch:
            process(batch)
    finally:
        decoder.close()
        for detector in detectors.values():
            detector.close()

    def mean(values: list[float]) -> float | None:
        return round(float(np.mean(values)), 6) if values else None

    def percentile(values: list[float], q: float) -> float | None:
        return round(float(np.percentile(values, q)), 6) if values else None

    union = max(totals["reference_boxes"], totals["candidate_boxes"], 1)
    return {
        "video": str(video),
        "frames": frames_seen,
        "reference": {"model": str(reference), **{"boxes": totals["reference_boxes"]}},
        "candidate": {"model": str(candidate), **{"boxes": totals["candidate_boxes"]}},
        "matched_boxes": totals["matched"],
        "match_rate": round(totals["matched"] / union, 6),
        "matched_iou_mean": mean(ious),
        "matched_iou_p1": percentile(ious, 1),
        "score_abs_diff_mean": mean(score_diffs),
        "score_abs_diff_max": round(max(score_diffs), 6) if score_diffs else None,
        "box_corner_diff_px_mean": mean(corner_diffs_px),
        "box_corner_diff_px_p99": percentile(corner_diffs_px, 99),
        "unmatched_confident_boxes": {
            "only_reference": confident_only["reference"],
            "only_candidate": confident_only["candidate"],
            "score_threshold": CONFIDENT,
        },
        "detector_ms_per_frame": {
            name: round(1000 * value / max(frames_seen, 1), 2) for name, value in seconds.items()
        },
        "speedup": round(seconds["reference"] / max(seconds["candidate"], 1e-9), 3),
    }
