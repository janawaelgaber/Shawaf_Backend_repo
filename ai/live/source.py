"""SCRUM-86. Read RTSP or the local fixture into memory."""

import os
import time
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from urllib.parse import urlsplit
from uuid import UUID

import av

SAMPLE = Path(__file__).resolve().parents[2] / "deployment/fixtures/sample.mp4"


@dataclass
class FrameSource:
    camera_id: UUID
    config_version: int
    open: bool = False

    def frames(self, rtsp_url: str | None, stop: Event, *, sample: Path = SAMPLE):
        """Yield (time in seconds, BGR array). None separates disconnected runs."""
        if rtsp_url is not None and urlsplit(rtsp_url).scheme not in ("rtsp", "rtsps"):
            raise ValueError("Expected an RTSP source")
        delay = 1
        while not stop.is_set():
            try:
                if rtsp_url is None:
                    # Local test override only. A request cannot supply a file path.
                    path = os.environ.get("SHAWAF_LIVE_FIXTURE") if sample == SAMPLE else None
                    source = av.open(str(path or sample))
                else:
                    source = av.open(rtsp_url, format="rtsp", timeout=(5, 5),
                                     options={"rtsp_transport": "tcp"})
                with source:
                    stream = source.streams.video[0]
                    started = time.monotonic()
                    first_pts = None
                    for frame in source.decode(stream):
                        if stop.is_set():
                            return
                        timestamp = time.monotonic()
                        if rtsp_url is None and frame.time is not None:
                            if first_pts is None:
                                first_pts = frame.time
                            # Pace fixture playback so cooldown follows real time.
                            timestamp = started + frame.time - first_pts
                            if stop.wait(max(0, timestamp - time.monotonic())):
                                return
                        self.open = True
                        delay = 1
                        if max(frame.width, frame.height) > 1920:
                            ratio = 1280 / max(frame.width, frame.height)
                            frame = frame.reformat(width=max(2, int(frame.width * ratio)),
                                                   height=max(2, int(frame.height * ratio)))
                        yield timestamp, frame.to_ndarray(format="bgr24")
            except (av.FFmpegError, OSError, IndexError):
                pass
            finally:
                self.open = False
            if not stop.is_set():
                yield None
                stop.wait(delay)
                delay = min(delay * 2, 30)
