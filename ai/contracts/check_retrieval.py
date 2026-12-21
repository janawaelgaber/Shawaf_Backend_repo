"""Offline real-weight check of index_video and search (SCRUM-140, SCRUM-47 to SCRUM-50).

Adapted from the AI team's ai/contracts/check_retrieval.py (Event-detection-Benchmarking, branch
back-end, 315349b) so it runs against our functions, which return IndexResult and SearchHits
models. Changes: answers are compared through model_dump(mode="json"), and forget_video is the
AI team's package call (our index module does not expose it). Detection, tracking and ReID run
inside index_video through ai/packages/tracks.py.

Temporary fixtures and a temporary index database are used; any network connection fails the check.

    python -m ai.contracts.check_retrieval
"""

import json
import os
import socket
import tempfile
import time
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import av
import numpy as np
from PIL import Image, ImageDraw


def _fixture(path, colors):
    with av.open(str(path), "w", format="avi") as output:
        stream = output.add_stream("ffv1", rate=4)
        stream.width, stream.height = 320, 240
        stream.pix_fmt = "yuv420p"
        for color in colors:
            picture = Image.new("RGB", (320, 240), "white")
            pen = ImageDraw.Draw(picture)
            pen.ellipse((139, 10, 181, 52), fill="tan")
            pen.polygon([(123, 54), (197, 54), (235, 135), (207, 139), (187, 93),
                         (187, 161), (133, 161), (133, 93), (113, 139), (85, 135)], fill=color)
            pen.rectangle((133, 162, 155, 232), fill="black")
            pen.rectangle((165, 162, 187, 232), fill="black")
            for _ in range(16):
                frame = av.VideoFrame.from_image(picture)
                for packet in stream.encode(frame):
                    output.mux(packet)
        for packet in stream.encode():
            output.mux(packet)


def _run(root):
    from ai.packages.index import index_video
    from ai.packages.search import search
    from ai.packages.vendor.nlp import forget_video

    a, b, org, cam = [str(uuid4()) for _ in range(4)]
    first, second = root / "two.avi", root / "one.avi"
    _fixture(first, ["red", "blue"])
    _fixture(second, ["green"])
    indexes = []
    for path, video in [(first, a), (second, b)]:
        before = time.perf_counter()
        result = index_video(str(path), video, org, cam).model_dump(mode="json")
        indexes.append(round(1000 * (time.perf_counter() - before), 1))
        if result != {"video_id": video, "status": "completed", "error": None}:
            raise RuntimeError(result)
    queries = []
    timings = []
    for color in ("red", "blue", "green", "red", "blue", "red", "blue", "red", "blue", "green"):
        before = time.perf_counter()
        answer = search("a person in a " + color + " shirt", [a, b], None, True, 3).model_dump(mode="json")
        timings.append(1000 * (time.perf_counter() - before))
        if set(answer) != {"hits"} or len(answer["hits"]) != 3:
            raise RuntimeError("Unexpected hits envelope or moment count")
        for hit in answer["hits"]:
            if (set(hit) != {"video_id", "score", "match_start_ms", "match_end_ms"}
                    or hit["video_id"] not in (a, b) or not np.isfinite(hit["score"])
                    or hit["match_start_ms"] not in (0, 4000)
                    or hit["match_end_ms"] != hit["match_start_ms"] + 4000):
                raise RuntimeError("Unexpected hit shape or source time")
        best = answer["hits"][0]
        queries.append([color, "A" if best["video_id"] == a else "B", best["match_start_ms"]])
    filtered = search("a person in a red shirt", [b], None, True, 3).model_dump(mode="json")
    if len(filtered["hits"]) != 1 or filtered["hits"][0]["video_id"] != b:
        raise RuntimeError("Unauthorized video in response")
    forget_video(b)
    if search("a person wearing green", [b], None, True, 1).model_dump(mode="json") != {"hits": []}:
        raise RuntimeError("Deleted video remains searchable")
    from ai.packages.vendor.nlp.encoder import SPACE

    print(json.dumps({"embedding_space": SPACE, "contract_passed": True,
                      "index_call_ms": indexes, "query_count": len(timings),
                      "mean_query_ms": round(float(np.mean(timings)), 1),
                      "illustrative_top_hits": queries[:3]}, indent=2))


def main():
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        env = dict(PACKAGE_MODE="real", SHAWAF_NLP_DB=str(root / "test.sqlite3"),
                   HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", YOLO_OFFLINE="1")
        with patch.dict(os.environ, env), patch.object(
                socket.socket, "connect", side_effect=AssertionError("Network request")):
            _run(root)


if __name__ == "__main__":
    main()
