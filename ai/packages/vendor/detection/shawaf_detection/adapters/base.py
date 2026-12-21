from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from shawaf_detection.contracts import (
    AttributeRecord,
    DetectionRecord,
    EvidenceAsset,
    TrackedObservation,
    TrackletRecord,
    WindowRecord,
)


@dataclass(slots=True)
class DecodedFrame:
    frame_index: int
    timestamp_ms: int
    image: np.ndarray

    @property
    def height(self) -> int:
        return int(self.image.shape[0])

    @property
    def width(self) -> int:
        return int(self.image.shape[1])


@dataclass(frozen=True, slots=True)
class VideoProbe:
    duration_ms: int
    width: int
    height: int
    fps: float


@dataclass(frozen=True, slots=True)
class MediaSource:
    """One file of a video processed in chunks, placed on the video's timeline.

    The pipeline's timestamp of a frame is ``frame pts (ms) + shift_ms``; ``first_ms`` and
    ``last_ms`` are the pipeline timestamps of the first and last frame read from this file.
    ``frame_offset`` is added to the file's frame indexes; ``frames`` is the number of frames
    decoded from the file, so the next file starts at ``frame_offset + frames``.
    """

    path: str
    shift_ms: int
    first_ms: int
    last_ms: int
    frame_offset: int
    frames: int


class VideoDecoder(Protocol):
    def probe(self) -> VideoProbe: ...
    def frames(self, sample_every_n_frames: int = 1) -> Iterable[DecodedFrame]: ...
    def close(self) -> None: ...


class DetectorAdapter(Protocol):
    model_name: str
    model_version: str

    def load(self) -> None: ...
    def predict(self, frames: Sequence[DecodedFrame]) -> list[list[DetectionRecord]]: ...
    def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class TrackerUpdate:
    observations: dict[str, list[TrackedObservation]]


class TrackerAdapter(Protocol):
    name: str
    version: str
    available: bool

    def load(self) -> None: ...
    def update(
        self, frame: DecodedFrame, detections: Sequence[DetectionRecord]
    ) -> TrackerUpdate: ...
    def finalize(self) -> list[TrackletRecord]: ...
    def close(self) -> None: ...


class AttributeAdapter(Protocol):
    name: str
    version: str
    available: bool

    def load(self) -> None: ...
    def predict(
        self, evidence: Sequence[EvidenceAsset], windows: Sequence[WindowRecord] | None = None
    ) -> list[AttributeRecord]: ...
    def close(self) -> None: ...


class EvidenceSelectorAdapter(Protocol):
    name: str
    version: str
    available: bool

    def select(
        self,
        media_path: str | Sequence[MediaSource],
        tracklets: Sequence[TrackletRecord],
        observations: dict[str, list[TrackedObservation]],
    ) -> list[EvidenceAsset]: ...
    def close(self) -> None: ...

