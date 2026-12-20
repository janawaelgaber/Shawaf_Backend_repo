"""SCRUM-136. The caller supplies the final playback interval in milliseconds."""

import subprocess
from pathlib import Path

from imageio_ffmpeg import get_ffmpeg_exe

from ai.contracts.object_keys import clip_object_key
from ai.media import storage
from ai.media.probe import probe
from ai.persistence.models import ClipJob


def cut(source: Path, output: Path, start_ms: int, end_ms: int) -> None:
    # Re-encode instead of copying from the preceding keyframe. Keep the
    # original aspect ratio within the requested 1280 x 720 canvas.
    subprocess.run([
        get_ffmpeg_exe(), "-nostdin", "-v", "error", "-xerror",
        "-protocol_whitelist", "file", "-format_whitelist", "mov,matroska,avi,mpegts,webm",
        "-ss", f"{start_ms}ms", "-i", str(source), "-t", f"{end_ms - start_ms}ms",
        "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "libx264",
        "-vf", "scale=1280:720:force_original_aspect_ratio=decrease:force_divisible_by=2,"
               "pad=1280:720:(ow-iw)/2:(oh-ih)/2,setsar=1",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(output),
    ], check=True, stderr=subprocess.PIPE)
    probe(output)  # Never publish an empty clip.


def create_clip(job: ClipJob) -> str:
    start, end = job.playback_start_ms, job.playback_end_ms
    key = clip_object_key(str(job.video_id), start, end)
    with storage.download(job.media_ref) as source:
        output = source.with_name("clip.mp4")
        cut(source, output, start, end)
        storage.upload_clip(output, key)
    return key
