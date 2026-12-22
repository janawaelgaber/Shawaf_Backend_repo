from typing import Any
from uuid import UUID

from ai.contracts.packages import DetectionList, PackageMode
from ai.packages.event_stream import LiveWindow
from ai.pipeline.validation import check_detection, get_mode, guarded, load_vendor


def _rows(raw: Any) -> list:
    """The detection rows from either events package answer, so an upgrade is a file swap.

    Events 2.0.0 returns {"detections": [...]}; events 2.1.0 returns the list of rows itself.
    Any other shape is a package failure, never "no event".
    """
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict) and set(raw) == {"detections"} and isinstance(raw["detections"], list):
        return raw["detections"]
    raise ValueError("events package must return {'detections': [...]} or a list of detection rows")


def detect_events(camera_id: UUID, frames: Any) -> DetectionList:
    if get_mode() is PackageMode.UNCONNECTED:
        return DetectionList(detections=[])
    vendor = load_vendor("events")
    camera = UUID(str(camera_id))

    def run() -> DetectionList:
        # A stream owns its overlap cache. Standalone package checks stay stateless.
        if isinstance(frames, LiveWindow):
            raw = frames.candidates(vendor, camera)
        else:
            raw = vendor.detect_events(camera_id, frames)
        checked = [check_detection(item, camera) for item in _rows(raw)]
        return DetectionList(detections=[item for item in checked if item is not None])

    return guarded(run)
