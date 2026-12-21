"""Entity analysis windows for the attribute adapter (shared architecture, section 6).

Windows belong to integration's window builder; this is the baseline the reference pipeline uses:
one entity window per tracklet that has evidence crops, spanning its first to last crop
(end exclusive), listing the other tracklets visible in that interval as context.
"""

from __future__ import annotations

from collections import defaultdict
from uuid import UUID, uuid5

from shawaf_detection.contracts import EvidenceAsset, TrackletRecord, WindowRecord


def entity_window_id(processing_run_id: UUID, tracklet_id: UUID, start_ms: int, end_ms: int) -> UUID:
    return uuid5(processing_run_id, f"attribute-window:{tracklet_id}:{start_ms}:{end_ms}")


def build_entity_windows(
    tracklets: list[TrackletRecord],
    evidence: list[EvidenceAsset],
    *,
    processing_run_id: UUID,
    video_ref: str,
) -> list[WindowRecord]:
    crops: dict[UUID, list[EvidenceAsset]] = defaultdict(list)
    for item in evidence:
        if item.kind == "image_crop" and item.tracklet_id is not None and item.timestamp_ms is not None:
            crops[item.tracklet_id].append(item)
    windows = []
    for tracklet in tracklets:
        items = crops.get(tracklet.tracklet_id)
        if not items:
            continue
        start_ms = min(item.timestamp_ms for item in items)
        end_ms = max(item.timestamp_ms for item in items) + 1
        visible = [
            other.tracklet_id
            for other in tracklets
            if other.start_ms < end_ms and start_ms < other.end_ms
        ]
        windows.append(
            WindowRecord(
                window_id=entity_window_id(processing_run_id, tracklet.tracklet_id, start_ms, end_ms),
                kind="entity",
                start_ms=start_ms,
                end_ms=end_ms,
                target_tracklet_id=tracklet.tracklet_id,
                visible_tracklet_ids=visible,
                video_ref=video_ref,
                evidence_ids=[item.evidence_id for item in items],
            )
        )
    return windows
