"""Bounded-memory window sampling from actual presentation times."""
from pathlib import Path

import av
import numpy as np
from PIL import Image

from .encoder import CONFIG, get_encoder, normalized
from .errors import IndexFailure

_WINDOW = CONFIG["window_ms"]
_STEP = CONFIG["sampling_ms"]
_REGION_FACTORY = None


def register_track_provider(factory):
    """Optional upstream integration. Create one independent provider per video.

    factory(path) returns a callback taking (PIL RGB image, timestamp_ms).
    It yields (local_track_key, (left, top, right, bottom)) in pixel coordinates.
    Local keys serve only to pool crops and are never returned or persisted.
    """
    global _REGION_FACTORY
    if factory is not None and not callable(factory):
        raise TypeError("Expected a track provider factory or None")
    _REGION_FACTORY = factory


def _pixels(image):
    side = max(image.size)
    square = Image.new("RGB", (side, side), (127, 127, 127))
    square.paste(image, ((side-image.width)//2, (side-image.height)//2))
    return np.asarray(square.resize((224, 224), Image.Resampling.BILINEAR))


def _sample(image, stamp, provider):
    if provider is None:
        return {None: _pixels(image)}
    crops = {}
    for key, box in provider(image, stamp):
        left, top, right, bottom = map(round, box)
        if not (0 <= left < right <= image.width and 0 <= top < bottom <= image.height):
            raise IndexFailure("INVALID_TRACK_BOX")
        if key in crops or key is None:
            raise IndexFailure("INVALID_TRACK_KEY")
        crops[key] = _pixels(image.crop((left, top, right, bottom)))
    return crops or {None: _pixels(image)}


def _moments(samples, start, end):
    if not samples or end <= start:
        return []
    encoder = get_encoder()
    result = []
    for frames in samples.values():
        vector = normalized(encoder.images(frames).mean(axis=0))
        result.append((start, end, len(frames) < 2, encoder.captions(vector), vector))
    return result


def _read(stream, container, provider):
    rate = stream.average_rate
    period = 1000. / float(rate) if rate and rate > 0 else 0.
    first = previous = None
    window = next_sample = 0
    samples = {}
    end = 0
    rows = []
    for ordinal, frame in enumerate(container.decode(stream)):
        if frame.is_corrupt:
            raise IndexFailure("CORRUPT_FRAME")
        if frame.pts is not None and frame.time_base:
            pts = float(frame.pts * frame.time_base * 1000)
            if first is None:
                first = pts - ordinal * period
            stamp = round(pts - first)
        elif period:
            stamp = round(ordinal * period)
        else:
            raise IndexFailure("MISSING_TIMESTAMPS")
        if stamp < 0 or (previous is not None and stamp < previous):
            raise IndexFailure("INVALID_TIMESTAMPS")
        delta = stamp - previous if previous is not None else 0
        previous = stamp
        duration = getattr(frame, "duration", 0)
        step = float(duration * frame.time_base * 1000) if duration and frame.time_base else 0.
        end = stamp + max(1, round(step or delta or period))
        if stamp >= window + _WINDOW:
            rows.extend(_moments(samples, window, window + _WINDOW))
            window = stamp // _WINDOW * _WINDOW
            samples = {}
        if stamp >= next_sample:
            rgb = frame.to_image().convert("RGB")
            for key, crop in _sample(rgb, stamp, provider).items():
                samples.setdefault(key, []).append(crop)
            next_sample = (stamp // _STEP + 1) * _STEP
    if previous is None:
        raise IndexFailure("NO_DECODABLE_FRAMES")
    rows.extend(_moments(samples, window, min(window + _WINDOW, end)))
    return rows


def build(video_path):
    try:
        path = Path(video_path)
    except TypeError as exc:
        raise IndexFailure("INVALID_VIDEO_PATH") from exc
    if not path.is_file():
        raise IndexFailure("VIDEO_NOT_FOUND")
    factory = _REGION_FACTORY
    provider = factory(path) if factory is not None else None
    try:
        with av.open(str(path.resolve()), mode="r") as container:
            if not container.streams.video:
                raise IndexFailure("NO_VIDEO_STREAM")
            return _read(container.streams.video[0], container, provider)
    except av.error.FFmpegError as exc:
        raise IndexFailure("VIDEO_DECODE_FAILED") from exc
