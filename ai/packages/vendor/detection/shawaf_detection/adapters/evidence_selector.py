from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from uuid import UUID, uuid5

import av
import cv2
import numpy as np

from shawaf_detection.adapters.base import MediaSource
from shawaf_detection.config import EvidenceConfig
from shawaf_detection.contracts import EvidenceAsset, TrackedObservation, TrackletRecord


class QualityEvidenceSelector:
    name = "detected-size-diverse-tracklet-crops"
    version = "1"
    available = True

    def __init__(
        self,
        config: EvidenceConfig,
        *,
        artifact_dir: Path,
        processing_run_id: UUID,
    ) -> None:
        self.config = config
        self.artifact_dir = artifact_dir
        self.processing_run_id = processing_run_id

    def _choose(
        self, observations: list[TrackedObservation]
    ) -> list[TrackedObservation]:
        detected = [item for item in observations if item.observation_source == "detected"]
        candidates = detected or observations
        if len(candidates) <= self.config.max_crops_per_tracklet:
            return candidates
        candidates = sorted(candidates, key=lambda item: item.timestamp_ms)
        bins = np.array_split(np.asarray(candidates, dtype=object), self.config.max_crops_per_tracklet)
        return [
            max(
                group.tolist(),
                key=lambda item: (item.bbox.x2 - item.bbox.x1) * (item.bbox.y2 - item.bbox.y1),
            )
            for group in bins
            if len(group)
        ]

    def select(
        self,
        media_path: str | Sequence[MediaSource],
        tracklets: list[TrackletRecord],
        observations: dict[str, list[TrackedObservation]],
    ) -> list[EvidenceAsset]:
        """Crops for the chosen observations. ``media_path`` is the video file, or, for a video
        processed in chunks, every chunk file with its place on the video timeline."""
        requested: dict[int, list[tuple[TrackletRecord, TrackedObservation]]] = {}
        for tracklet in tracklets:
            for observation in self._choose(observations.get(str(tracklet.tracklet_id), [])):
                requested.setdefault(observation.timestamp_ms, []).append((tracklet, observation))
        if not requested:
            return []

        crop_root = self.artifact_dir / "evidence/crops"
        crop_root.mkdir(parents=True, exist_ok=True)
        pending = sorted(requested)
        if isinstance(media_path, str):
            parts = [(media_path, 0, pending)]
        else:
            parts = [
                (source.path, source.shift_ms,
                 [ms for ms in pending if source.first_ms <= ms <= source.last_ms])
                for source in media_path
            ]  # fmt: skip
        output: list[EvidenceAsset] = []
        resolved = 0
        for path, shift_ms, timestamps in parts:
            if timestamps:
                resolved += self._extract(path, shift_ms, timestamps, requested, output)
        if resolved != len(pending):
            raise RuntimeError("could not resolve every selected observation timestamp in the video")
        return output

    def _extract(
        self,
        media_path: str,
        shift_ms: int,
        pending: list[int],
        requested: dict[int, list[tuple[TrackletRecord, TrackedObservation]]],
        output: list[EvidenceAsset],
    ) -> int:
        """Decode one file and crop the requested timestamps (video timeline = pts + shift_ms).
        Returns how many timestamps were found."""
        pointer = 0
        with av.open(media_path) as container:
            stream = container.streams.video[0]
            stream.thread_type = "AUTO"
            for frame in container.decode(stream):
                if pointer >= len(pending):
                    break
                if frame.pts is None or frame.time_base is None:
                    continue
                timestamp_ms = round(float(frame.pts * frame.time_base) * 1000) + shift_ms
                while pointer < len(pending) and timestamp_ms >= pending[pointer]:
                    target_ms = pending[pointer]
                    image = frame.to_ndarray(format="bgr24")
                    height, width = image.shape[:2]
                    for tracklet, observation in requested[target_ms]:
                        box = observation.bbox
                        x1 = max(0, int(np.floor(box.x1 * width)))
                        y1 = max(0, int(np.floor(box.y1 * height)))
                        x2 = min(width, int(np.ceil(box.x2 * width)))
                        y2 = min(height, int(np.ceil(box.y2 * height)))
                        if x2 - x1 < 2 or y2 - y1 < 2:
                            continue
                        crop = image[y1:y2, x1:x2]
                        evidence_id = uuid5(
                            self.processing_run_id,
                            f"evidence:{tracklet.tracklet_id}:{target_ms}",
                        )
                        relative = Path("evidence/crops") / str(tracklet.tracklet_id) / f"{target_ms}.jpg"
                        destination = self.artifact_dir / relative
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        ok, encoded = cv2.imencode(
                            ".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, self.config.jpeg_quality]
                        )
                        if not ok:
                            raise RuntimeError(f"failed to encode evidence crop {destination}")
                        destination.write_bytes(encoded.tobytes())
                        output.append(
                            EvidenceAsset(
                                evidence_id=evidence_id,
                                kind="image_crop",
                                media_ref=str(relative),
                                timestamp_ms=target_ms,
                                tracklet_id=tracklet.tracklet_id,
                                bbox=box,
                            )
                        )
                    pointer += 1
        return pointer

    def close(self) -> None:
        return None

