from __future__ import annotations

import importlib.util
import re
import sys
from collections.abc import Sequence
from types import ModuleType, SimpleNamespace
from uuid import UUID, uuid5

import cv2
import numpy as np

from shawaf_detection.adapters.base import DecodedFrame, TrackerUpdate
from shawaf_detection.config import TrackerConfig
from shawaf_detection.contracts import (
    BoundingBox,
    DetectionRecord,
    ObservationSource,
    TrackedObservation,
    TrackletRecord,
)


def _iou(a: np.ndarray, b: np.ndarray) -> float:
    x1, y1 = np.maximum(a[:2], b[:2])
    x2, y2 = np.minimum(a[2:], b[2:])
    intersection = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    return intersection / max(area_a + area_b - intersection, 1e-12)


class TrackletAssembler:
    """Turns native tracker rows into stable system tracklets and typed observations.

    Shared by every tracker adapter: native IDs become deterministic UUIDs, boxes are normalized to
    the original frame, and each output box is marked ``detected`` when it overlaps an actual
    detection (IoU >= 0.5) or ``predicted`` when the tracker is coasting.
    """

    available = True

    def __init__(
        self,
        config: TrackerConfig,
        *,
        processing_run_id: UUID,
        camera_id: str,
        width: int,
        height: int,
        fps: float,
        duration_ms: int,
    ) -> None:
        self.config = config
        self.name = config.name
        self.processing_run_id = processing_run_id
        self.camera_id = camera_id
        self.width = width
        self.height = height
        self.fps = fps
        self.duration_ms = duration_ms
        self._native_to_system: dict[int, UUID] = {}
        self._first_ms: dict[UUID, int] = {}
        self._last_ms: dict[UUID, int] = {}

    def _assemble(
        self,
        frame: DecodedFrame,
        detections: Sequence[DetectionRecord],
        tracked: np.ndarray,
    ) -> TrackerUpdate:
        """Convert ``tracked`` rows ``[native_id, x1, y1, w, h, score]`` (pixels) for one frame."""
        detection_boxes = np.asarray(
            [
                [
                    d.bbox.x1 * self.width,
                    d.bbox.y1 * self.height,
                    d.bbox.x2 * self.width,
                    d.bbox.y2 * self.height,
                ]
                for d in detections
            ],
            dtype=np.float64,
        ).reshape(-1, 4)
        result: dict[str, list[TrackedObservation]] = {}
        for row in tracked:
            native_id = int(row[0])
            system_id = self._native_to_system.setdefault(
                native_id, uuid5(self.processing_run_id, f"tracklet:{native_id}")
            )
            x1, y1, width, height, score = map(float, row[1:6])
            matched = None
            if len(detections):
                # IoU of this tracker box with every detection, one pair at a time
                tracked_box = np.asarray([x1, y1, x1 + width, y1 + height], dtype=np.float64)
                best_iou, best_index = max(
                    (_iou(tracked_box, detection_boxes[index]), index)
                    for index in range(len(detections))
                )
                if best_iou >= 0.5:
                    matched = detections[best_index]
            observation = TrackedObservation(
                timestamp_ms=frame.timestamp_ms,
                bbox=BoundingBox(
                    x1=max(0.0, min(1.0, x1 / self.width)),
                    y1=max(0.0, min(1.0, y1 / self.height)),
                    x2=max(0.0, min(1.0, (x1 + width) / self.width)),
                    y2=max(0.0, min(1.0, (y1 + height) / self.height)),
                ),
                detection_score=matched.detection_score if matched else max(0.0, min(1.0, score)),
                observation_source=(
                    ObservationSource.DETECTED if matched else ObservationSource.PREDICTED
                ),
                source_detection_id=matched.detection_id if matched else None,
            )
            result.setdefault(str(system_id), []).append(observation)
            self._first_ms.setdefault(system_id, frame.timestamp_ms)
            self._last_ms[system_id] = frame.timestamp_ms
        return TrackerUpdate(observations=result)

    def finalize(self) -> list[TrackletRecord]:
        frame_ms = max(1, round(1000 / max(self.fps, 1)))
        return [
            TrackletRecord(
                tracklet_id=system_id,
                camera_id=self.camera_id,
                start_ms=self._first_ms[system_id],
                end_ms=min(self.duration_ms, self._last_ms[system_id] + frame_ms),
                observations_ref=f"observations/{system_id}.jsonl",
            )
            for system_id in sorted(self._first_ms, key=str)
        ]


class ShawafTrackerAdapter(TrackletAssembler):
    """Streaming bridge to the CAT / ByteTrack / BoT-SORT / TrackTrack benchmark wrappers."""

    version = "shawaf-tracking-v1"

    def __init__(self, config: TrackerConfig, **kwargs) -> None:
        super().__init__(config, **kwargs)
        self._module: ModuleType | None = None
        self._adapter = None
        self._previous_gray: np.ndarray | None = None
        self._frame_number = 0

    def _load_tracking_module(self) -> ModuleType:
        source = self.config.tracking_repository / "mot_pipeline.py"
        if not source.is_file():
            raise FileNotFoundError(f"tracking integration module not found: {source}")
        spec = importlib.util.spec_from_file_location("shawaf_tracking_mot_pipeline", source)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"cannot import tracking integration module: {source}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module

    def load(self) -> None:
        module = self._load_tracking_module()
        if self.name not in module.ADAPTERS:
            raise ValueError(f"unsupported tracker {self.name!r}; choose from {sorted(module.ADAPTERS)}")
        package_root = self.config.vendored_package
        package = package_root / "mottrk"
        package_ready = (
            (package / "cat/tracker/cat.py").is_file()
            if self.name == "CAT"
            else package.is_dir()
        )
        if not package_ready:
            package_root.mkdir(parents=True, exist_ok=True)
            if self.name == "CAT":
                self._vendor_cat(module, package_root)
            else:
                required = {
                    "ByteTrack": self.config.upstream_repositories / "ByteTrack",
                    "BoT-SORT": self.config.upstream_repositories / "BoT-SORT",
                    "TrackTrack": self.config.upstream_repositories / "TrackTrack",
                    "CAT": self.config.upstream_repositories / "CAT",
                }
                missing = [str(path) for path in required.values() if not path.is_dir()]
                if missing:
                    raise FileNotFoundError(
                        "non-CAT tracker vendoring uses ShawafTracking.build_trackers and requires "
                        f"all upstream clones; missing: {', '.join(missing)}"
                    )
                module.build_trackers(str(self.config.upstream_repositories), str(package_root))
        if str(package_root) not in sys.path:
            sys.path.insert(0, str(package_root))
        # CAT imports ``lap`` at module import time. ShawafTracking provides a
        # tested SciPy-based compatibility module when the native wheel is absent.
        module.ensure_lap(str(package_root))

        defaults = dict(module.DEFAULTS[self.name][self.config.dataset_profile])
        tuned_path = self.config.tracking_repository / "configs/tuned_thresholds.json"
        if tuned_path.is_file():
            import json

            tuned = json.loads(tuned_path.read_text(encoding="utf-8"))
            defaults.update(tuned.get(self.config.dataset_profile, {}).get(self.name, {}))
        self._module = module
        self._adapter = module.ADAPTERS[self.name](self.config.dataset_profile, **defaults)
        sequence = SimpleNamespace(
            name="uploaded-video",
            dataset=self.config.dataset_profile,
            width=self.width,
            height=self.height,
            fps=int(round(self.fps)),
        )
        self._adapter.start(sequence)

    def _vendor_cat(self, module: ModuleType, package_root) -> None:
        source = self.config.upstream_repositories / "CAT"
        if not source.is_dir():
            raise FileNotFoundError(f"CAT upstream source is missing: {source}")
        destination = package_root / "mottrk"
        module._write(str(destination / "__init__.py"), "")
        cat_destination = destination / "cat"
        module._write(str(cat_destination / "__init__.py"), "")
        for subdirectory, filenames in (
            ("tracker", ["assoc.py", "cat.py", "ecc.py", "kalmanfilter.py", "kf_tracker.py"]),
            ("utils", ["bbox.py", "settings.py", "utils.py"]),
        ):
            module._write(str(cat_destination / subdirectory / "__init__.py"), "")
            for filename in filenames:
                value = module._read(str(source / subdirectory / filename))
                value = re.sub(
                    r"^from (tracker|utils)\.", r"from mottrk.cat.\1.", value, flags=re.MULTILINE
                )
                for pattern, replacement in module.NUMPY_FIXES:
                    value = re.sub(pattern, replacement, value)
                module._write(str(cat_destination / subdirectory / filename), value)

    def _camera_warp(self, image: np.ndarray) -> np.ndarray:
        identity = np.eye(2, 3, dtype=np.float32)
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        if not self.config.use_camera_motion_compensation or self._previous_gray is None:
            self._previous_gray = gray
            return identity
        points = cv2.goodFeaturesToTrack(
            self._previous_gray, maxCorners=1000, qualityLevel=0.01, minDistance=8, blockSize=3
        )
        if points is None or len(points) < 6:
            self._previous_gray = gray
            return identity
        current, status, _ = cv2.calcOpticalFlowPyrLK(self._previous_gray, gray, points, None)
        self._previous_gray = gray
        if current is None or status is None:
            return identity
        mask = status.reshape(-1).astype(bool)
        if mask.sum() < 6:
            return identity
        warp, _ = cv2.estimateAffinePartial2D(
            points.reshape(-1, 2)[mask], current.reshape(-1, 2)[mask], method=cv2.RANSAC
        )
        return warp.astype(np.float32) if warp is not None else identity

    def update(
        self, frame: DecodedFrame, detections: list[DetectionRecord]
    ) -> TrackerUpdate:
        if self._adapter is None or self._module is None:
            raise RuntimeError("tracker is not loaded")
        self._frame_number += 1
        pixel_detections = np.asarray(
            [
                [
                    d.bbox.x1 * self.width,
                    d.bbox.y1 * self.height,
                    d.bbox.x2 * self.width,
                    d.bbox.y2 * self.height,
                    d.detection_score,
                ]
                for d in detections
            ],
            dtype=np.float32,
        ).reshape(-1, 5)
        warp = self._camera_warp(frame.image)
        raw = self._adapter.step(pixel_detections, warp)
        sequence = SimpleNamespace(width=self.width, height=self.height)
        tracked = self._module.postfilter(raw, sequence)
        return self._assemble(frame, detections, tracked)

    def close(self) -> None:
        self._adapter = None
        self._previous_gray = None
