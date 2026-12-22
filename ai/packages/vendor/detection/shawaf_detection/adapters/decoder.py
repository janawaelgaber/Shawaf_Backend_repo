from __future__ import annotations

from pathlib import Path
from typing import Iterable

import av

from shawaf_detection.adapters.base import DecodedFrame, VideoProbe


class PyAVVideoDecoder:
    """Decode frames using presentation timestamps from the original media timeline."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._container: av.container.InputContainer | None = None
        # every frame decoded by frames(), including those skipped by sampling
        self.decoded_frames = 0

    def _open(self) -> av.container.InputContainer:
        if self._container is None:
            self._container = av.open(str(self.path))
        return self._container

    def probe(self) -> VideoProbe:
        container = self._open()
        stream = container.streams.video[0]
        width, height = stream.codec_context.width, stream.codec_context.height
        fps = float(stream.average_rate) if stream.average_rate is not None else 0.0
        duration_ms = 0
        if stream.duration is not None and stream.time_base is not None:
            duration_ms = round(float(stream.duration * stream.time_base) * 1000)
        elif container.duration is not None:
            duration_ms = round(container.duration / av.time_base * 1000)
        if not width or not height or duration_ms <= 0 or fps <= 0:
            raise ValueError("video must expose positive dimensions, duration, and frame rate")
        return VideoProbe(duration_ms=duration_ms, width=width, height=height, fps=fps)

    def frames(self, sample_every_n_frames: int = 1) -> Iterable[DecodedFrame]:
        if sample_every_n_frames < 1:
            raise ValueError("sample_every_n_frames must be positive")
        container = self._open()
        stream = container.streams.video[0]
        # Frame-level multithreaded decoding; output frames and timestamps are unchanged.
        stream.thread_type = "AUTO"
        last_timestamp = -1
        for frame_index, frame in enumerate(container.decode(stream)):
            self.decoded_frames = frame_index + 1
            if frame_index % sample_every_n_frames:
                continue
            if frame.pts is None or frame.time_base is None:
                raise ValueError(f"frame {frame_index} has no presentation timestamp")
            timestamp_ms = round(float(frame.pts * frame.time_base) * 1000)
            if timestamp_ms < 0 or timestamp_ms < last_timestamp:
                raise ValueError("video timestamps must be nonnegative and monotonic")
            last_timestamp = timestamp_ms
            yield DecodedFrame(
                frame_index=frame_index,
                timestamp_ms=timestamp_ms,
                image=frame.to_ndarray(format="bgr24"),
            )

    def close(self) -> None:
        if self._container is not None:
            self._container.close()
            self._container = None

    def __enter__(self) -> "PyAVVideoDecoder":
        self._open()
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

