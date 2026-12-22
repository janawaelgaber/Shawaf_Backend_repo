from __future__ import annotations

import hashlib
import logging
import math
import sys
from pathlib import Path
from typing import Sequence
from uuid import UUID, uuid5

from shawaf_detection.adapters.base import DecodedFrame
from shawaf_detection.config import DetectorConfig
from shawaf_detection.contracts import BoundingBox, DetectionRecord


def inference_shape(height: int, width: int, image_size: int, stride: int = 32) -> tuple[int, int]:
    """Smallest stride-aligned (height, width) that letterboxes the frame at ``image_size``.

    This is the rectangle PyTorch checkpoints already get from Ultralytics' automatic padding
    (384 x 640 for 1080p at 640). Exported models (ONNX, TensorRT) get no automatic padding, so
    passing it explicitly keeps them from processing a full square.
    """
    scale = image_size / max(height, width)
    return (
        math.ceil(round(height * scale) / stride) * stride,
        math.ceil(round(width * scale) / stride) * stride,
    )


class UltralyticsPersonDetector:
    model_name = "yolo26s-person"

    def __init__(
        self,
        model_path: Path,
        config: DetectorConfig,
        device: str,
        processing_run_id: UUID,
    ) -> None:
        self.model_path = model_path
        self.config = config
        self.device = device
        self.processing_run_id = processing_run_id
        self._model = None
        # The weights format is part of the version, so outputs show which runtime produced them.
        model_format = model_path.suffix.lstrip(".") or "pt"
        self.model_version = f"ultralytics-8.4.185-{model_format}"

    @property
    def model_sha256(self) -> str:
        digest = hashlib.sha256()
        with self.model_path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def load(self) -> None:
        if not self.model_path.is_file():
            raise FileNotFoundError(self.model_path)
        from ultralytics import YOLO

        # Ultralytics logs backend messages ("Loading best.onnx ...") through a handler bound to
        # stdout. stdout is reserved for the CLI's JSON result, so move them to stderr.
        from ultralytics.utils import LOGGER

        for handler in LOGGER.handlers:
            if isinstance(handler, logging.StreamHandler) and handler.stream is sys.stdout:
                handler.setStream(sys.stderr)
        from shawaf_detection.model_cache import cached

        key = ("detector", str(self.model_path.resolve()), str(self.device))
        self._model = cached(key, lambda: YOLO(str(self.model_path), task="detect"))
        names = self._model.names
        if set(names.values()) != {"person"}:
            raise ValueError(f"checkpoint must contain only the person class, got {names}")

    def predict(self, frames: Sequence[DecodedFrame]) -> list[list[DetectionRecord]]:
        if self._model is None:
            raise RuntimeError("detector is not loaded")
        if not frames:
            return []
        results = self._model.predict(
            source=[frame.image for frame in frames],
            conf=self.config.confidence_threshold,
            iou=self.config.iou_threshold,
            imgsz=inference_shape(
                frames[0].height, frames[0].width, self.config.image_size
            ),
            device=self.device,
            # Ultralytics 8.4 replaced ``half`` with ``quantize`` (16 = FP16, None = FP32);
            # passing ``half`` prints a deprecation warning to stdout on every call.
            quantize=16 if self.config.half and str(self.device).startswith("cuda") else None,
            verbose=False,
            stream=False,
        )
        import torch

        output: list[list[DetectionRecord]] = []
        for frame, result in zip(frames, results, strict=True):
            frame_records: list[DetectionRecord] = []
            boxes = result.boxes
            if boxes is not None:
                # one device-to-host copy per frame instead of three; float64 holds the float32 /
                # float16 values exactly, so the records (and their ids) are unchanged
                rows = boxes.xyxyn.new_empty((len(boxes), 6), dtype=torch.float64)
                rows[:, :4], rows[:, 4], rows[:, 5] = boxes.xyxyn, boxes.conf, boxes.cls
                rows = rows.cpu().tolist()
                for ordinal, row in enumerate(rows):
                    xyxy, confidence, class_id = row[:4], row[4], row[5]
                    native_class_id = int(class_id)
                    if result.names[native_class_id] != "person":
                        continue
                    # frame + rank only: stable when a replay's boxes differ by GPU rounding
                    detection_id = uuid5(
                        self.processing_run_id, f"detection:{frame.frame_index}:{ordinal}"
                    )
                    frame_records.append(
                        DetectionRecord(
                            detection_id=detection_id,
                            frame_index=frame.frame_index,
                            timestamp_ms=frame.timestamp_ms,
                            bbox=BoundingBox(x1=xyxy[0], y1=xyxy[1], x2=xyxy[2], y2=xyxy[3]),
                            detection_score=float(confidence),
                            native_class_id=native_class_id,
                        )
                    )
            output.append(frame_records)
        return output

    def close(self) -> None:
        self._model = None

