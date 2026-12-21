from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field


class ConfigModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DetectorConfig(ConfigModel):
    confidence_threshold: float = Field(default=0.25, ge=0, le=1)
    iou_threshold: float = Field(default=0.7, ge=0, le=1)
    image_size: int = Field(default=640, gt=0)
    batch_size: int = Field(default=4, gt=0)
    sample_every_n_frames: int = Field(default=1, gt=0)
    # FP16 inference; only applied on CUDA devices (ignored on CPU).
    half: bool = True


class ReIDConfig(ConfigModel):
    """Hybrid only: appearance features (ShawafTracking/shawaf_hybrid_reid) to cut ID switches."""

    enabled: bool = True
    # OSNet-AIN x1.0 checkpoint from the ReID team (see setup.sh for the download).
    checkpoint: Path = Path("reid/03_backbones_R0__OSNet_R0__seed2__model_best.pth")
    # Device for the ReID network; defaults to the pipeline device.
    device: str | None = None
    # FP16 and CUDA-graph replay, both only applied on CUDA.
    half: bool = True
    cuda_graphs: bool = True
    # Optional TensorRT engine for the ReID backbone, made by `shawaf-detect build-reid-engine`
    # on the same GPU model. Replaces the PyTorch backbone and CUDA graphs; its own precision
    # (FP16 or FP32, chosen when it was built) applies instead of `half`.
    engine: Path | None = None
    # Offline tracklet stitching by appearance after the run (recorded video only).
    stitch: bool = True


class TrackerConfig(ConfigModel):
    enabled: bool = False
    # "Hybrid" (ShawafHybrid, default) or one of the benchmark wrappers: CAT, ByteTrack,
    # BoT-SORT, TrackTrack.
    name: str = "Hybrid"
    dataset_profile: str = "MOT17"
    tracking_repository: Path = Path("../ShawafTracking")
    # Only used by the benchmark wrappers (not by Hybrid).
    upstream_repositories: Path = Path(".runtime/tracker_repos")
    vendored_package: Path = Path(".runtime/tracking_pkgs")
    # true / false, or "auto" (Hybrid): estimate camera motion on the first frames and stop
    # when the camera is fixed (saves the per-frame optical flow on CCTV footage).
    use_camera_motion_compensation: Literal["auto"] | bool = True
    # Hybrid only: overrides applied on top of the selected parameters
    # (shawaf_hybrid/configs/best_params.json, or shawaf_hybrid_reid/configs/best_params_reid.json
    # when ReID is enabled).
    parameters: dict[str, bool | int | float] = Field(default_factory=dict)
    reid: ReIDConfig = ReIDConfig()


class AttributeConfig(ConfigModel):
    enabled: bool = False
    model_path: Path = Path("attributes_best.pt")
    batch_size: int = Field(default=16, gt=0)
    aggregation: str = "median"


class EvidenceConfig(ConfigModel):
    enabled: bool = True
    max_crops_per_tracklet: int = Field(default=5, gt=0)
    jpeg_quality: int = Field(default=90, ge=1, le=100)


class OutputConfig(ConfigModel):
    root: Path = Path("artifacts")
    preserve_frame_detections: bool = True


class PipelineConfig(ConfigModel):
    schema_version: str = "1.0"
    pipeline_version: str = "detection-v1"
    device: str = "cpu"
    model_path: Path = Path("best.pt")
    camera_id: str = "camera-unknown"
    # Overlap decoding (background thread), detection (main thread) and tracking + writing
    # (background thread). Output is identical either way; disable only for debugging.
    parallel_stages: bool = True
    detector: DetectorConfig = DetectorConfig()
    tracking: TrackerConfig = TrackerConfig()
    attributes: AttributeConfig = AttributeConfig()
    evidence: EvidenceConfig = EvidenceConfig()
    output: OutputConfig = OutputConfig()

    def canonical_bytes(self) -> bytes:
        value = self.model_dump(mode="json")
        return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()

    def sha256(self) -> str:
        return hashlib.sha256(self.canonical_bytes()).hexdigest()


def load_config(path: Path) -> PipelineConfig:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return PipelineConfig.model_validate(raw)
