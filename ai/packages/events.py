from typing import Any
from uuid import UUID

from ai.contracts.packages import DetectionList, PackageMode
from ai.pipeline.validation import check_detection, get_mode, guarded, load_vendor


def detect_events(camera_id: UUID, frames: Any) -> DetectionList:
    if get_mode() is PackageMode.UNCONNECTED:
        return DetectionList(detections=[])
    vendor = load_vendor("events")

    def run() -> DetectionList:
        raw = vendor.detect_events(camera_id, frames)
        checked = [check_detection(item) for item in raw]
        return DetectionList(detections=[item for item in checked if item is not None])

    return guarded(run)
