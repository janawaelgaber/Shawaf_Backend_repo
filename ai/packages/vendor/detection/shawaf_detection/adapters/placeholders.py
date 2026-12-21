from __future__ import annotations

from typing import Any, Sequence

from shawaf_detection.adapters.base import DecodedFrame, TrackerUpdate
from shawaf_detection.contracts import (
    AttributeRecord,
    DetectionRecord,
    EvidenceAsset,
    TrackletRecord,
    TrackedObservation,
)


class UnavailableTrackerAdapter:
    """Stable integration boundary until the tracker implementation is delivered."""

    name = "tracker-placeholder"
    version = "0"
    available = False

    def load(self) -> None:
        return None

    def update(
        self, frame: DecodedFrame, detections: Sequence[DetectionRecord]
    ) -> TrackerUpdate:
        raise RuntimeError("tracking adapter is not implemented")

    def finalize(self) -> list[TrackletRecord]:
        raise RuntimeError("tracking adapter is not implemented")

    def close(self) -> None:
        return None


class UnavailableAttributeAdapter:
    """Stable integration boundary until the appearance model is delivered."""

    name = "attributes-placeholder"
    version = "0"
    available = False

    def load(self) -> None:
        return None

    def predict(self, evidence: Sequence[EvidenceAsset], windows=None) -> list[AttributeRecord]:
        raise RuntimeError("attribute adapter is not implemented")

    def close(self) -> None:
        return None


class UnavailableEvidenceSelector:
    name = "evidence-selector-placeholder"
    version = "0"
    available = False

    def select(
        self,
        media_path: str,
        tracklets: Sequence[TrackletRecord],
        observations: dict[str, list[TrackedObservation]],
    ) -> list[EvidenceAsset]:
        raise RuntimeError("evidence selector is not implemented")

    def close(self) -> None:
        return None
