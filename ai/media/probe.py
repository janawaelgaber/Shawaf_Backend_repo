"""Read video metadata and verify that the first frame actually decodes."""

from pathlib import Path

import av

from ai.contracts.models.callbacks import MediaInfo


class InvalidVideo(ValueError):
    pass


def probe(path: Path) -> MediaInfo:
    try:
        with path.open("rb") as file, av.open(file, options={"protocol_whitelist": "pipe"}) as source:
            stream = source.streams.video[0]
            frame = next(source.decode(stream))
            duration = (
                round(stream.duration * stream.time_base * 1000)
                if stream.duration is not None else round(source.duration / 1000)
            )
            fps = float(stream.average_rate or stream.guessed_rate or 0)
            if duration <= 0 or fps <= 0:
                raise InvalidVideo("Missing video metadata")
            return MediaInfo(
                duration_ms=duration, width=frame.width, height=frame.height,
                fps=fps, codec=stream.codec_context.name,
            )
    except (av.FFmpegError, StopIteration, IndexError, TypeError, ValueError) as exc:
        raise InvalidVideo("Cannot probe video") from exc
