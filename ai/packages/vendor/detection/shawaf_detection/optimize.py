"""Prepare a GPU server once: FP16 check, TensorRT engines for the detector and the ReID backbone,
and a configuration that uses only what passed its check.

Engines run only on the GPU model and TensorRT version they were built with, so this runs on the
production machine (again after a GPU, driver or TensorRT change). Each step falls back to the
previous setting when it fails: FP16 -> FP32, TensorRT -> PyTorch. The written configuration then
never uses something that changed the results.
"""

from __future__ import annotations

import json
import shutil
import time
import traceback
from pathlib import Path
from typing import Any
from uuid import UUID

import numpy as np
import yaml

from shawaf_detection.config import PipelineConfig, load_config

# Detector engine accepted when it finds the same boxes as the PyTorch model.
MIN_MATCH_RATE = 0.98
MIN_MATCHED_IOU = 0.95
# FP16 accepted when the detector finds about as many boxes and ReID features agree.
MAX_FP16_BOX_DIFFERENCE = 0.02
MIN_FP16_COSINE = 0.99


def _cuda_index(device: str) -> int:
    return int(device.split(":", 1)[1]) if ":" in device else 0


def fp16_check(config: PipelineConfig, video: Path, frames: int = 16, every: int = 3) -> dict:
    """FP16 against FP32 on real frames: detector box count, ReID feature cosine similarity.
    Some GPUs (e.g. GTX 1650) silently produce no boxes or NaN features in FP16."""
    from shawaf_detection.adapters.decoder import PyAVVideoDecoder
    from shawaf_detection.adapters.ultralytics_detector import UltralyticsPersonDetector

    decoder = PyAVVideoDecoder(video)
    try:
        selected = []
        for frame in decoder.frames(every):
            selected.append(frame)
            if len(selected) >= frames:
                break
    finally:
        decoder.close()

    boxes: dict[bool, list] = {}
    for half in (False, True):
        detector_config = config.detector.model_copy(update={"half": half})
        detector = UltralyticsPersonDetector(config.model_path, detector_config, config.device, UUID(int=0))
        detector.load()
        boxes[half] = detector.predict(selected)
        detector.close()
    n32 = sum(map(len, boxes[False]))
    n16 = sum(map(len, boxes[True]))
    detector_ok = n32 > 0 and abs(n16 - n32) <= MAX_FP16_BOX_DIFFERENCE * n32

    report: dict[str, Any] = {"detector_boxes": {"fp32": n32, "fp16": n16}, "detector_ok": detector_ok}
    reid = config.tracking.reid
    if config.tracking.enabled and reid.enabled:
        from shawaf_detection.adapters.hybrid_tracker import load_reid_embedder_module

        module, preprocessing = load_reid_embedder_module(config.tracking)
        device = reid.device or config.device
        e32 = module.ReIDEmbedder(str(reid.checkpoint), device=device, half=False, graphs=False, **preprocessing)
        e16 = module.ReIDEmbedder(str(reid.checkpoint), device=device, half=True, graphs=False, **preprocessing)
        cosines = []
        for frame, records in zip(selected, boxes[False], strict=True):
            if not records:
                continue
            h, w = frame.image.shape[:2]
            pixel = np.asarray(
                [[r.bbox.x1 * w, r.bbox.y1 * h, r.bbox.x2 * w, r.bbox.y2 * h] for r in records],
                dtype=np.float32,
            )
            similarity = (e32.embed(frame.image, pixel) * e16.embed(frame.image, pixel)).sum(1)
            cosines.append(float(np.nan_to_num(similarity, nan=-1.0).min()))
        min_cosine = min(cosines) if cosines else 1.0
        report["reid_min_cosine"] = round(min_cosine, 5)
        report["reid_ok"] = min_cosine >= MIN_FP16_COSINE
    else:
        report["reid_ok"] = True
    report["fp16_ok"] = bool(report["detector_ok"] and report["reid_ok"])
    return report


def build_detector_engine(
    config: PipelineConfig, video: Path, engine_dir: Path, half: bool, max_frames: int = 300
) -> dict:
    """Export the detector to TensorRT on its GPU and compare it with the PyTorch model."""
    from ultralytics import YOLO

    from shawaf_detection.compare import compare_detectors

    started = time.perf_counter()
    exported = YOLO(str(config.model_path)).export(
        format="engine",
        imgsz=config.detector.image_size,
        batch=config.detector.batch_size,
        dynamic=True,
        half=half,
        device=_cuda_index(config.device),
        verbose=False,
    )
    engine = engine_dir / f"detector_{'fp16' if half else 'fp32'}.engine"
    engine_dir.mkdir(parents=True, exist_ok=True)
    shutil.move(str(exported), engine)
    build_seconds = time.perf_counter() - started
    detector_config = config.detector.model_copy(update={"half": half})
    report = compare_detectors(
        video, config.model_path, engine, detector_config, config.device, max_frames=max_frames
    )
    passed = report["match_rate"] >= MIN_MATCH_RATE and (report["matched_iou_mean"] or 0) >= MIN_MATCHED_IOU
    return {
        "engine": str(engine),
        "build_seconds": round(build_seconds, 1),
        "match_rate": report["match_rate"],
        "matched_iou_mean": report["matched_iou_mean"],
        "detector_ms_per_frame": report["detector_ms_per_frame"],
        "speedup": report.get("speedup"),
        "required": {"match_rate": MIN_MATCH_RATE, "matched_iou_mean": MIN_MATCHED_IOU},
        "passed": bool(passed),
    }


def optimize(
    config_path: Path,
    video: Path,
    output: Path,
    *,
    engine_dir: Path = Path("engines"),
    detector_engine: bool = True,
    reid_engine: bool = True,
) -> dict:
    """Run the checks and builds, write ``output`` (a config) and ``output`` + ``.report.json``."""
    config = load_config(config_path)
    if not str(config.device).startswith("cuda"):
        raise ValueError(f"optimize needs a CUDA device, the config has device {config.device}")
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    report: dict[str, Any] = {"config": str(config_path), "video": str(video)}

    def step(name: str, function):
        try:
            report[name] = function()
        except Exception as exc:  # noqa: BLE001 - a failed step keeps the previous setting
            report[name] = {"passed": False, "error": str(exc) or exc.__class__.__name__}
            report[name]["traceback"] = traceback.format_exc(limit=5)
        return report[name]

    fp16 = step("fp16", lambda: fp16_check(config, video))
    fp16_ok = bool(fp16.get("fp16_ok"))
    detector_half = bool(fp16.get("detector_ok", False))
    reid_half = bool(fp16.get("reid_ok", False)) and fp16_ok
    raw["detector"]["half"] = detector_half
    raw.setdefault("tracking", {}).setdefault("reid", {})["half"] = reid_half
    config = PipelineConfig.model_validate(raw)

    if detector_engine:
        built = step(
            "detector_engine",
            lambda: build_detector_engine(config, video, engine_dir, detector_half),
        )
        if built.get("passed"):
            raw["model_path"] = built["engine"]

    reid = config.tracking.reid
    if reid_engine and config.tracking.enabled and reid.enabled:
        from shawaf_detection.reid_engine import build_and_verify

        attempts = []
        for half in ([True, False] if reid_half else [False]):
            name = f"reid_engine_{'fp16' if half else 'fp32'}"
            engine = engine_dir / f"reid_{'fp16' if half else 'fp32'}.engine"
            engine_dir.mkdir(parents=True, exist_ok=True)
            result = step(name, lambda half=half, engine=engine: build_and_verify(config, video, engine, half=half))
            attempts.append(name)
            if result.get("passed"):
                raw["tracking"]["reid"]["engine"] = str(engine)
                break

    raw = PipelineConfig.model_validate(raw).model_dump(mode="json")
    summary = {
        "detector": raw["model_path"],
        "detector_fp16": raw["detector"]["half"],
        "reid_backbone": raw["tracking"]["reid"].get("engine") or "PyTorch",
        "reid_fp16": raw["tracking"]["reid"]["half"],
    }
    report["result"] = summary
    header = (
        f"# Written by `shawaf-detect optimize` from {config_path} on this GPU.\n"
        "# TensorRT engines run only on the GPU model and TensorRT version they were built with:\n"
        "# run optimize again after changing either. Report: "
        f"{output.name}.report.json\n"
        f"# {json.dumps(summary)}\n"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(header + yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    Path(f"{output}.report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    return report
