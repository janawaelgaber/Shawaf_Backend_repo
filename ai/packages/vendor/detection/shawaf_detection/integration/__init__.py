"""Shared-architecture interface of the detection, tracking and attributes team.

Adapters (load / predict / close, section 2 of SHAWAF Shared Architecture v1.0):
    TrackingAdapter      FrameBatch -> tracking envelope (tracklets) + observations
    AttributesAdapter    CropBatch (entity windows + crops) -> attributes envelope
Helpers for integration's worker (ai/media, window builder):
    ChunkDecoder         one file / sequential chunk -> Frame batches on the video timeline
    select_evidence      quality crops per tracklet -> EvidenceAsset records + JPEGs
    build_entity_windows one entity window per tracklet -> WindowRecord
Reference flow: integration.reference.run_video (CLI: shawaf-detect run-adapters).
"""

from shawaf_detection.integration.attributes import AttributesAdapter
from shawaf_detection.integration.media import ChunkDecoder, select_evidence
from shawaf_detection.integration.tracking import TrackerState, TrackingAdapter
from shawaf_detection.integration.types import (
    AdapterContext,
    CropBatch,
    Frame,
    FrameBatch,
    TrackingResult,
)
from shawaf_detection.windows import build_entity_windows

__all__ = [
    "AdapterContext",
    "AttributesAdapter",
    "ChunkDecoder",
    "CropBatch",
    "Frame",
    "FrameBatch",
    "TrackerState",
    "TrackingAdapter",
    "TrackingResult",
    "build_entity_windows",
    "select_evidence",
]
