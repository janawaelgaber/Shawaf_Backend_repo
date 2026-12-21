from __future__ import annotations

import importlib.util
import inspect
import json
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import numpy as np

from shawaf_detection.adapters.base import DecodedFrame, TrackerUpdate
from shawaf_detection.adapters.shawaf_tracker import TrackletAssembler
from shawaf_detection.config import TrackerConfig
from shawaf_detection.contracts import DetectionRecord, TrackletRecord

HYBRID_PACKAGE = "shawaf_hybrid"
HYBRID_REID_PACKAGE = "shawaf_hybrid_reid"
# Keys of best_params_reid.json read by the adapter itself, not by HybridTracker.
STITCH_KEYS = ("stitch", "stitch_sim", "stitch_gap")
# CUDA-graph batch sizes for ReID. Larger crops batches are split into chunks of 32; above 32 crops
# graphs give no speed-up (ShawafTracking reid_eager_vs_graphs_v3.csv), and capturing 64 and 128
# took 11 of 12 s of startup on a GTX 1650.
REID_GRAPH_BUCKETS = (4, 8, 16, 32)
# use_camera_motion_compensation: auto -> frames measured before deciding, and the largest motion
# (pixels of shift, or the same at 2000 px for rotation / zoom) that still counts as a fixed camera.
STATIC_CAMERA_PROBE_FRAMES = 30
STATIC_CAMERA_MAX_PIXELS = 0.5


def hybrid_source_dir(config: TrackerConfig) -> Path:
    package = HYBRID_REID_PACKAGE if config.reid.enabled else HYBRID_PACKAGE
    return config.tracking_repository / package


def hybrid_required_files(config: TrackerConfig) -> tuple[str, ...]:
    if config.reid.enabled:
        return (
            "hybrid_tracker.py",
            "mot_pipeline.py",
            "reid_embedder.py",
            "configs/best_params_reid.json",
        )
    return ("hybrid_tracker.py", "mot_pipeline.py", "configs/best_params.json")


def _load_module(name: str, source: Path) -> ModuleType:
    if not source.is_file():
        raise FileNotFoundError(f"ShawafHybrid module not found: {source}")
    spec = importlib.util.spec_from_file_location(name, source)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot import ShawafHybrid module: {source}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def load_reid_embedder_module(config: TrackerConfig) -> tuple[ModuleType, dict[str, Any]]:
    """The ShawafHybrid + ReID embedder module and its calibrated preprocessing keywords."""
    source = config.tracking_repository / HYBRID_REID_PACKAGE
    module = _load_module("shawaf_hybrid_reid_embedder", source / "reid_embedder.py")
    calibration_path = source / "configs/reid_calibration.json"
    preprocessing: dict[str, Any] = {}
    if calibration_path.is_file():
        calibration = json.loads(calibration_path.read_text(encoding="utf-8"))
        preprocessing = dict(calibration.get("reid_kw", {}))
        if "size" in preprocessing:
            preprocessing["size"] = tuple(preprocessing["size"])
    return module, preprocessing


class HybridTrackerAdapter(TrackletAssembler):
    """Streaming bridge to ShawafHybrid (ShawafTracking/shawaf_hybrid), or ShawafHybrid + ReID
    (ShawafTracking/shawaf_hybrid_reid) when ``tracking.reid.enabled``.

    Per frame, the same steps as the benchmarked ``HybridAdapter``: score filter (``min_conf``),
    greedy NMS (``nms``), optional NMS-deleted boxes, FastCMC camera motion and
    ``HybridTracker.update``, followed by the shared ``postfilter``. With ReID the tracker gets a
    feature callback over the prepared boxes (it asks only for boxes whose match is ambiguous), and
    ``finalize`` joins tracklets of the same person by appearance (``stitch_tracks``) when the
    selected parameters enable stitching.

    The benchmark adapter memoises NMS by ``id(frame_array)``, which is only safe for cached
    detections. In a stream, freed arrays reuse ids, so this adapter applies NMS itself every frame.
    """

    def __init__(self, config: TrackerConfig, *, device: str = "cpu", **kwargs: Any) -> None:
        super().__init__(config, **kwargs)
        self.version = "shawaf-hybrid-reid-v1" if config.reid.enabled else "shawaf-hybrid-v1"
        self.device = config.reid.device or device
        self.parameters: dict[str, Any] = {}
        self.merged_tracklets: dict[str, str] = {}
        self._tracker = None
        self._cmc = None
        self._embedder = None
        self._hybrid: ModuleType | None = None
        self._pipeline: ModuleType | None = None
        self._step = 0
        self._rows: list[np.ndarray] = []
        # "fixed" / "moving" once decided by use_camera_motion_compensation: auto
        self.camera_motion: str | None = None
        self._largest_motion = 0.0
        # per-run timings for metrics.json (the embedder is shared between runs, so keep its start)
        self._cmc_seconds = 0.0
        self._reid_start = (0.0, 0, 0)

    def _resolve_parameters(self) -> dict[str, Any]:
        """Repository defaults, then the selected/tuned values, then config overrides."""
        assert self._pipeline is not None and self._hybrid is not None
        profile = self.config.dataset_profile
        defaults = self._pipeline.DEFAULTS["Hybrid"]
        if profile not in defaults:
            raise ValueError(f"unknown dataset_profile {profile!r}; choose from {sorted(defaults)}")
        parameters = dict(defaults[profile])
        source = hybrid_source_dir(self.config)
        if self.config.reid.enabled:
            best_path = source / "configs/best_params_reid.json"
            section = "reid_offline" if self.config.reid.stitch else "reid_online"
            best = json.loads(best_path.read_text(encoding="utf-8"))
            if profile not in best.get(section, {}):
                raise ValueError(f"{best_path} has no {section} settings for {profile!r}")
            parameters.update(best[section][profile])
        else:
            best_path = source / "configs/best_params.json"
            if best_path.is_file():
                best = json.loads(best_path.read_text(encoding="utf-8"))
                parameters.update(best.get("Hybrid", {}).get(profile, {}))
        accepted = set(inspect.signature(self._hybrid.HybridTracker.__init__).parameters)
        accepted -= {"self", "img_w", "img_h", "_ignored"}
        if self.config.reid.enabled:
            accepted |= set(STITCH_KEYS)
        unknown = set(self.config.parameters) - set(parameters) - accepted
        if unknown:
            raise ValueError(f"unknown Hybrid tracker parameters: {sorted(unknown)}")
        parameters.update(self.config.parameters)
        return parameters

    def _load_embedder(self) -> None:
        checkpoint = self.config.reid.checkpoint
        if not checkpoint.is_file():
            raise FileNotFoundError(
                f"ReID checkpoint not found: {checkpoint}. Download it with setup.sh, or set "
                "tracking.reid.enabled: false for motion-only tracking."
            )
        embedder_module, preprocessing = load_reid_embedder_module(self.config)
        engine = self.config.reid.engine
        if engine is not None and not engine.is_file():
            raise FileNotFoundError(
                f"ReID TensorRT engine not found: {engine}. Build it with "
                "`shawaf-detect build-reid-engine`, or remove tracking.reid.engine."
            )
        from shawaf_detection.model_cache import cached

        key = (
            "reid",
            str(checkpoint.resolve()),
            self.device,
            self.config.reid.half,
            self.config.reid.cuda_graphs,
            str(engine.resolve()) if engine is not None else None,
            json.dumps(preprocessing, sort_keys=True, default=str),
        )
        self._embedder = cached(
            key,
            lambda: embedder_module.ReIDEmbedder(
                str(checkpoint),
                device=self.device,
                half=self.config.reid.half,
                graphs=self.config.reid.cuda_graphs,
                buckets=REID_GRAPH_BUCKETS,
                engine=str(engine) if engine is not None else None,
                **preprocessing,
            ),
        )

    def load(self) -> None:
        source = hybrid_source_dir(self.config)
        self._hybrid = _load_module("shawaf_hybrid_tracker", source / "hybrid_tracker.py")
        # The benchmark pipeline imports ``hybrid_tracker`` by its plain name.
        sys.modules["hybrid_tracker"] = self._hybrid
        self._pipeline = _load_module("shawaf_hybrid_mot_pipeline", source / "mot_pipeline.py")
        self.parameters = self._resolve_parameters()
        if self.parameters.get("reid"):
            self._load_embedder()
            embedder = self._embedder
            self._reid_start = (embedder.seconds, embedder.n_calls, embedder.n_crops)
        self._cmc_seconds = 0.0
        self._hybrid.HybridTracker.reset_ids()
        tracker_parameters = {
            key: value for key, value in self.parameters.items() if key not in STITCH_KEYS
        }
        self._tracker = self._hybrid.HybridTracker(self.width, self.height, **tracker_parameters)
        self._cmc = (
            self._hybrid.FastCMC() if self.config.use_camera_motion_compensation else None
        )
        self._step = 0
        self._rows = []
        self.merged_tracklets = {}

    def _prepare(self, detections: np.ndarray, nms_threshold: float) -> np.ndarray:
        assert self._pipeline is not None
        kept = detections[detections[:, 4] >= self.parameters["min_conf"]]
        if nms_threshold < 1.0 and len(kept):
            kept = self._pipeline.nms_np(kept, nms_threshold)
        return kept

    def update(
        self, frame: DecodedFrame, detections: Sequence[DetectionRecord]
    ) -> TrackerUpdate:
        if self._tracker is None or self._hybrid is None or self._pipeline is None:
            raise RuntimeError("tracker is not loaded")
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
        prepared = self._prepare(pixel_detections, self.parameters["nms"])
        deleted = None
        if self.parameters.get("recover_del"):
            loose = self._prepare(pixel_detections, self.parameters.get("nms_del", 0.95))
            deleted = self._hybrid.deleted_detections(prepared, loose)
        warp = None
        if self._cmc is not None:
            started = time.perf_counter()
            warp = self._cmc.apply(frame.image, prepared[:, :4])
            self._cmc_seconds += time.perf_counter() - started
        if warp is not None and self.config.use_camera_motion_compensation == "auto":
            self._probe_camera(warp)
        if self._embedder is not None and len(prepared):
            embedder, image = self._embedder, frame.image

            def features(indices: np.ndarray) -> np.ndarray:
                return embedder.embed(image, prepared[indices])

            raw = self._tracker.update(prepared, warp, deleted, features)
        else:
            raw = self._tracker.update(prepared, warp, deleted)
        sequence = SimpleNamespace(width=self.width, height=self.height)
        tracked = self._pipeline.postfilter(np.asarray(raw).reshape(-1, 6), sequence)
        self._step += 1
        if self.parameters.get("stitch") and len(tracked):
            # [step, native_id, x, y, w, h, score] for stitch_tracks; gaps count tracker steps.
            self._rows.append(np.column_stack([np.full(len(tracked), self._step), tracked]))
        return self._assemble(frame, detections, tracked)

    def stats(self) -> dict[str, Any]:
        """Time spent in ReID and camera-motion estimation during this run (part of tracking)."""
        result: dict[str, Any] = {"camera_motion_seconds": round(self._cmc_seconds, 3)}
        if self._embedder is not None:
            seconds, calls, crops = self._reid_start
            result.update(
                reid_seconds=round(self._embedder.seconds - seconds, 3),
                reid_calls=self._embedder.n_calls - calls,
                reid_crops=self._embedder.n_crops - crops,
                reid_backend="tensorrt" if self.config.reid.engine is not None else "pytorch",
            )
        return result

    def _probe_camera(self, warp: np.ndarray) -> None:
        """Turn camera-motion compensation off when the first frames show a fixed camera."""
        shift = float(np.abs(warp[:, 2]).max())
        linear = float(np.abs(np.asarray(warp)[:, :2] - np.eye(2)).max()) * 2000.0
        self._largest_motion = max(self._largest_motion, shift, linear)
        if self._step + 1 >= STATIC_CAMERA_PROBE_FRAMES:
            if self._largest_motion < STATIC_CAMERA_MAX_PIXELS:
                self.camera_motion = "fixed"
                self._cmc = None
            else:
                self.camera_motion = "moving"
            print(
                f"[tracker] camera {self.camera_motion} (largest motion "
                f"{self._largest_motion:.2f} px in {STATIC_CAMERA_PROBE_FRAMES} frames)",
                file=sys.stderr,
            )
            self.config = self.config.model_copy(
                update={"use_camera_motion_compensation": self._cmc is not None}
            )

    def _stitch(self) -> None:
        """Join tracklets of the same person (appearance + space-time gate) after the run."""
        assert self._hybrid is not None and self._tracker is not None
        if not self._rows:
            return
        rows = np.vstack(self._rows)
        stitched, _ = self._hybrid.stitch_tracks(
            rows,
            self._tracker.gallery,
            max_gap=int(self.parameters.get("stitch_gap", 60)),
            min_sim=float(self.parameters.get("stitch_sim", 0.7)),
        )
        relabel = {
            int(old): int(new)
            for old, new in zip(rows[:, 1], stitched[:, 1], strict=True)
            if int(old) != int(new)
        }
        for native_id, root_id in relabel.items():
            old_system = self._native_to_system[native_id]
            root_system = self._native_to_system[root_id]
            self.merged_tracklets[str(old_system)] = str(root_system)
            self._first_ms[root_system] = min(
                self._first_ms[root_system], self._first_ms.pop(old_system)
            )
            self._last_ms[root_system] = max(
                self._last_ms[root_system], self._last_ms.pop(old_system)
            )

    def finalize(self) -> list[TrackletRecord]:
        if self.parameters.get("stitch") and not self.merged_tracklets:
            self._stitch()
        return super().finalize()

    def close(self) -> None:
        self._tracker = None
        self._cmc = None
        self._embedder = None
        self._rows = []


def build_tracker(config: TrackerConfig, **kwargs: Any) -> TrackletAssembler:
    """Choose the tracker adapter named in the configuration."""
    if config.name == "Hybrid":
        return HybridTrackerAdapter(config, **kwargs)
    from shawaf_detection.adapters.shawaf_tracker import ShawafTrackerAdapter

    kwargs.pop("device", None)
    return ShawafTrackerAdapter(config, **kwargs)
