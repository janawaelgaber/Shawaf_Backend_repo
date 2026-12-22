"""Media helpers for integration's worker (ai/media in the shared architecture).

ChunkDecoder reads one file (the whole video, or one sequential chunk of it) into Frame batches
on the original video timeline. Decoding runs in a background thread so it overlaps detection.
select_evidence picks quality crops per tracklet and writes them as JPEG files.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from pathlib import Path
from uuid import UUID

from shawaf_detection.adapters.base import MediaSource, VideoProbe
from shawaf_detection.concurrency import BackgroundIterator
from shawaf_detection.config import EvidenceConfig
from shawaf_detection.contracts import EvidenceAsset, TrackedObservation, TrackletRecord
from shawaf_detection.integration.types import Frame


class ChunkDecoder:
    """Frames of one file, placed on the video timeline.

    ``start_ms``: where the file's first frame is in the original video (exact; pass it when
    known). Without it: the file's own timestamps if they continue after ``previous`` (chunks cut
    with their original timestamps), else right after the previous chunk, from the number of
    frames before it and the frame rate (chunks whose timestamps restart at 0).
    ``previous``: the MediaSource of every earlier chunk of this video, in order.

        decoder = ChunkDecoder(path, previous=sources, fps=probe.fps)
        for frames in decoder.batches():
            ...
        sources.append(decoder.source)       # after the loop; needed by select_evidence
    """

    def __init__(
        self,
        path: str | Path,
        *,
        start_ms: int | None = None,
        previous: Sequence[MediaSource] = (),
        fps: float | None = None,
        batch_frames: int = 32,
        sample_every_n_frames: int = 1,
        background: bool = True,
    ) -> None:
        from shawaf_detection.adapters.decoder import PyAVVideoDecoder

        self.path = Path(path)
        self.start_ms = start_ms
        self.previous = list(previous)
        self.batch_frames = batch_frames
        self.sample_every_n_frames = sample_every_n_frames
        self.background = background
        self._decoder = PyAVVideoDecoder(self.path)
        self.probe: VideoProbe = self._decoder.probe()
        self.fps = fps or self.probe.fps
        self.source: MediaSource | None = None

    def _frames(self) -> Iterator[Frame]:
        previous_last = self.previous[-1].last_ms if self.previous else -1
        offset = (
            self.previous[-1].frame_offset + self.previous[-1].frames if self.previous else 0
        )
        video_first = self.previous[0].first_ms if self.previous else None
        shift = None
        first_local = last_ms = last_index = None
        for frame in self._decoder.frames(self.sample_every_n_frames):
            if shift is None:
                first_local = frame.timestamp_ms
                if self.start_ms is not None:
                    target = self.start_ms
                elif not self.previous or frame.timestamp_ms > previous_last:
                    target = frame.timestamp_ms
                else:
                    target = max(previous_last + 1, video_first + round(offset * 1000 / self.fps))
                shift = target - frame.timestamp_ms
                if target <= previous_last:
                    raise ValueError(
                        f"{self.path} starts at {target} ms, not after the previous chunk's "
                        f"last frame ({previous_last} ms)"
                    )
            if frame.timestamp_ms - first_local > self.probe.duration_ms + 1000:
                raise ValueError("frame timestamp exceeds the file's duration")
            last_ms = frame.timestamp_ms + shift
            last_index = frame.frame_index
            yield Frame(last_ms, frame.frame_index + offset, frame.image)
        if shift is None:
            raise ValueError(f"no frames could be decoded from {self.path}")
        decoded = getattr(self._decoder, "decoded_frames", 0) or last_index + 1
        self.source = MediaSource(
            path=str(self.path),
            shift_ms=shift,
            first_ms=first_local + shift,
            last_ms=last_ms,
            frame_offset=offset,
            frames=decoded,
        )

    def batches(self) -> Iterator[list[Frame]]:
        frames = self._frames()
        source = BackgroundIterator(frames, maxsize=2 * self.batch_frames) if self.background else frames
        batch: list[Frame] = []
        try:
            for frame in source:
                batch.append(frame)
                if len(batch) >= self.batch_frames:
                    yield batch
                    batch = []
            if batch:
                yield batch
        finally:
            if isinstance(source, BackgroundIterator):
                source.close()
            self._decoder.close()


def select_evidence(
    media: str | Path | Sequence[MediaSource],
    tracklets: Sequence[TrackletRecord],
    observations: dict[str, list[TrackedObservation]],
    *,
    output_dir: str | Path,
    processing_run_id: UUID,
    config: EvidenceConfig | None = None,
) -> list[EvidenceAsset]:
    """Up to ``max_crops_per_tracklet`` crops per tracklet (large, detected, spread over time),
    written to ``output_dir/evidence/crops/<tracklet_id>/<timestamp_ms>.jpg``; each asset's
    ``media_ref`` is that path relative to ``output_dir``. ``media``: the video file, or the
    MediaSource list of its chunks (all chunk files must still exist)."""
    from shawaf_detection.adapters.evidence_selector import QualityEvidenceSelector

    selector = QualityEvidenceSelector(
        config or EvidenceConfig(),
        artifact_dir=Path(output_dir),
        processing_run_id=processing_run_id,
    )
    try:
        target = str(media) if isinstance(media, (str, Path)) else list(media)
        if isinstance(target, list) and len(target) == 1 and target[0].shift_ms == 0:
            target = target[0].path
        return selector.select(target, list(tracklets), observations)
    finally:
        selector.close()
