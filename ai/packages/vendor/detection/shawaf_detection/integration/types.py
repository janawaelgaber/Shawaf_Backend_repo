"""In-process inputs and outputs of the adapters (SHAWAF Shared Architecture v1.0, sections 2-5).

These are Python objects passed between integration's worker and the adapters, never JSON on a
queue: frames carry numpy images. Every record inside an envelope is a contracts.py model dumped
to JSON-compatible dicts, valid against schemas/*.schema.json.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import numpy as np

from shawaf_detection.contracts import (
    DetectionRecord,
    EvidenceAsset,
    TrackedObservation,
    WindowRecord,
)

SCHEMA_VERSION = "1.0"


@dataclass(frozen=True, slots=True)
class AdapterContext:
    """Shared context (section 2). ``fps`` and ``duration_ms`` come from integration's media
    validation; without them the tracker estimates fps from the timestamps and ends the video one
    frame after its last frame."""

    job_id: UUID
    video_id: UUID
    processing_run_id: UUID
    camera_id: str
    schema_version: str = SCHEMA_VERSION
    fps: float | None = None
    duration_ms: int | None = None


@dataclass(slots=True)
class Frame:
    """One decoded frame. ``timestamp_ms``: original video timeline (media timestamps, never reset
    per chunk). ``frame_index``: decoding reference, increasing over the whole video. ``image``:
    BGR uint8 array (H, W, 3) at the original orientation and size."""

    timestamp_ms: int
    frame_index: int
    image: np.ndarray


@dataclass(slots=True)
class FrameBatch:
    """Section 4 FrameBatch. Send the frames of a video in order, in any number of batches.
    ``tracker_state``: None for the first batch of a video, afterwards the state the previous
    result returned. ``is_final_chunk``: True on the last batch (may have no frames)."""

    video_id: UUID
    processing_run_id: UUID
    frames: list[Frame]
    tracker_state: Any = None
    is_final_chunk: bool = False


@dataclass(slots=True)
class TrackingResult:
    """What TrackingAdapter.predict returns.

    ``envelope``: the tracking stage envelope (section 3), only on the final batch or on failure;
    None for intermediate batches, whose tracklets are not final yet (later frames can extend them
    and offline stitching can merge them).
    ``observations``: on the final batch, ordered observations per tracklet_id (str): integration
    stores each list as the JSONL file the tracklet's ``observations_ref`` names.
    ``detections``: every person box detected in this batch's frames (optional to store).
    ``tracker_state``: pass it in the next FrameBatch; None after the final batch or a failure.
    ``processed_until_ms``: last frame timestamp processed so far, for progress heartbeats.
    """

    envelope: dict[str, Any] | None
    tracker_state: Any
    observations: dict[str, list[TrackedObservation]] = field(default_factory=dict)
    detections: list[DetectionRecord] = field(default_factory=list)
    processed_until_ms: int = -1
    frames_processed: int = 0
    stats: dict[str, Any] = field(default_factory=dict)

    @property
    def failed(self) -> bool:
        return self.envelope is not None and self.envelope["status"] == "failed"


@dataclass(slots=True)
class CropBatch:
    """Input of AttributesAdapter.predict (section 4, selected crop input): the entity windows and
    the crops they cite. A crop comes from ``images[evidence_id]`` (BGR array) when given,
    otherwise from the file ``crop_root / evidence.media_ref``."""

    windows: list[WindowRecord]
    evidence: list[EvidenceAsset]
    images: dict[UUID, np.ndarray] = field(default_factory=dict)
    crop_root: str | None = None
