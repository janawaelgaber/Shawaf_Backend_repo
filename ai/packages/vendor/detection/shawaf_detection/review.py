"""Identity review: turn a pipeline run into ground truth by fixing IDs in the browser.

The tracker's boxes are mostly right; what needs a human is *who is who*. ``shawaf-detect review``
shows every tracklet as a strip of photos. The reviewer

* groups tracklets that are the same person ("Same person"),
* cuts a tracklet where its ID jumps to someone else (the scissors between two photos),
* marks tracklets that are not a person,

and exports ``ground_truth.zip`` (MOT 1.1, the same format CVAT exports) for
``shawaf-detect evaluate``.

Ground truth keeps the detected boxes of each kept piece and fills gaps of up to
``GAP_FILL_FRAMES`` frames by linear interpolation, so a person hidden for a moment is still
"there"; tracker-predicted boxes are not used. People the detector never found are not in the
ground truth (they would need drawing in CVAT).
"""

from __future__ import annotations

import json
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import pairwise
from pathlib import Path

import av
import cv2
import numpy as np

from shawaf_detection.annotation import load_tracklets, write_cvat_draft

PHOTOS_PER_TRACK = 24
PHOTO_HEIGHT = 160
GAP_FILL_FRAMES = 30
PAGE = Path(__file__).with_name("review.html")


def _review_dir(clip_dir: Path) -> Path:
    return clip_dir / "review"


def _run_dir(clip_dir: Path) -> Path:
    path = clip_dir / "run_dir.txt"
    if not path.is_file():
        raise FileNotFoundError(f"{path} is missing; create the clip with prepare-annotation")
    return Path(path.read_text().strip())


def _colour_signature(crop: np.ndarray) -> list[float]:
    """Hue/saturation histogram of the upper and lower body (clothing colours), L2-normalised.
    Used only to sort candidates in the page; it is independent of the ReID model."""
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    h = hsv.shape[0]
    parts = []
    for part in (hsv[int(0.15 * h) : int(0.5 * h)], hsv[int(0.5 * h) : int(0.9 * h)]):
        if part.size == 0:
            part = hsv
        hist = cv2.calcHist([part], [0, 1], None, [8, 4], [0, 180, 0, 256]).ravel()
        parts.append(hist / max(float(hist.sum()), 1.0))
    vector = np.concatenate(parts)
    return [round(float(v), 4) for v in vector / max(float(np.linalg.norm(vector)), 1e-9)]


def video_of(clip_dir: Path) -> Path:
    """The video being annotated: the original file (``video.txt``, from ``--full``) or the cut
    ``clip.mp4``."""
    pointer = clip_dir / "video.txt"
    return Path(pointer.read_text().strip()) if pointer.is_file() else clip_dir / "clip.mp4"


def build(clip_dir: Path, *, force: bool = False) -> Path:
    """Cut the photo strips and write ``review/tracks.json``. Returns the review directory."""
    clip_dir = clip_dir.resolve()
    out = _review_dir(clip_dir)
    index_path = out / "tracks.json"
    if index_path.is_file() and not force:
        return out
    clip = video_of(clip_dir)
    tracklets = load_tracklets(_run_dir(clip_dir), clip)
    (out / "photos").mkdir(parents=True, exist_ok=True)

    wanted: dict[int, list[tuple[int, int, tuple]]] = {}  # frame -> [(track, slot, box)]
    tracks = []
    for track_id, rows in enumerate(tracklets, start=1):
        detected = [row for row in rows if row[6]] or rows
        picks = np.unique(
            np.linspace(0, len(detected) - 1, min(PHOTOS_PER_TRACK, len(detected))).round()
        ).astype(int)
        photos = []
        for slot, pick in enumerate(picks):
            frame, x, y, w, h = detected[pick][:5]
            wanted.setdefault(frame, []).append((track_id, slot, (x, y, w, h)))
            photos.append({"frame": frame, "src": f"photos/{track_id}_{slot}.jpg"})
        tracks.append(
            {
                "id": track_id,
                "first": rows[0][0],
                "last": rows[-1][0],
                "detected": sum(1 for row in rows if row[6]),
                "photos": photos,
            }
        )

    signatures: dict[tuple[int, int], list[float]] = {}
    times: list[int] = []  # ms of every frame (the clip may have a variable frame rate)
    with av.open(str(clip)) as container:
        stream = container.streams.video[0]
        stream.thread_type = "AUTO"
        for index, frame in enumerate(container.decode(stream), start=1):
            times.append(round(float(frame.pts * frame.time_base) * 1000))
            if index not in wanted:
                continue
            image = frame.to_ndarray(format="bgr24")
            height, width = image.shape[:2]
            for track_id, slot, (x, y, w, h) in wanted[index]:
                pad_x, pad_y = 0.15 * w, 0.08 * h
                x1, y1 = max(0, int(x - pad_x)), max(0, int(y - pad_y))
                x2, y2 = min(width, int(x + w + pad_x)), min(height, int(y + h + pad_y))
                crop = image[y1:y2, x1:x2]
                if crop.size == 0:
                    crop = np.zeros((PHOTO_HEIGHT, PHOTO_HEIGHT // 2, 3), np.uint8)
                body = image[max(0, int(y)) : int(y + h), max(0, int(x)) : int(x + w)]
                signatures[(track_id, slot)] = _colour_signature(body if body.size else crop)
                scale = PHOTO_HEIGHT / crop.shape[0]
                crop = cv2.resize(crop, (max(1, round(crop.shape[1] * scale)), PHOTO_HEIGHT))
                cv2.imwrite(str(out / "photos" / f"{track_id}_{slot}.jpg"), crop)
    for track in tracks:
        for slot, photo in enumerate(track["photos"]):
            photo["colour"] = signatures.get((track["id"], slot))
    index_path.write_text(
        json.dumps({"clip": str(clip), "times": times, "tracks": tracks}, separators=(",", ":"))
    )
    return out


def ground_truth_rows(clip_dir: Path, state: dict) -> list[tuple]:
    """MOT rows ``(frame, person_id, x, y, w, h, 1.0)`` from the review decisions.

    ``state``: ``splits`` {track: [frame, ...]} (a piece starts at each frame), ``groups``
    [[piece, ...]] (pieces of one person), ``removed`` [piece]; a piece is ``"<track>@<frame>"``
    with the frame it starts at (the track's first frame for the first piece).
    """
    tracklets = load_tracklets(_run_dir(clip_dir), video_of(clip_dir))
    pieces: dict[str, list[tuple]] = {}
    for track_id, rows in enumerate(tracklets, start=1):
        cuts = sorted(int(f) for f in state.get("splits", {}).get(str(track_id), []))
        starts = [rows[0][0], *[c for c in cuts if rows[0][0] < c <= rows[-1][0]]]
        for start, end in zip(starts, [*starts[1:], None], strict=True):
            part = [r for r in rows if r[0] >= start and (end is None or r[0] < end)]
            if part:
                pieces[f"{track_id}@{start}"] = part
    removed = set(state.get("removed", []))
    person_of: dict[str, int] = {}
    next_person = 1
    for group in state.get("groups", []):
        members = [p for p in group if p in pieces and p not in removed and p not in person_of]
        if members:
            for piece in members:
                person_of[piece] = next_person
            next_person += 1
    for piece in sorted(pieces, key=lambda p: (pieces[p][0][0], p)):
        if piece not in removed and piece not in person_of:
            person_of[piece] = next_person
            next_person += 1

    rows_out = []
    for piece, person in person_of.items():
        detected = [r for r in pieces[piece] if r[6]]
        for (f0, *b0), (f1, *b1) in pairwise(detected):
            rows_out.append((f0, person, *b0[:4], 1.0))
            if 1 < f1 - f0 <= GAP_FILL_FRAMES:
                for f in range(f0 + 1, f1):
                    t = (f - f0) / (f1 - f0)
                    rows_out.append(
                        (f, person, *[a + t * (b - a) for a, b in zip(b0[:4], b1[:4])], 1.0)
                    )
        if detected:
            f, *b = detected[-1]
            rows_out.append((f, person, *b[:4], 1.0))
    # A person may appear twice in one frame when two grouped pieces overlap; keep the first.
    seen, unique = set(), []
    for row in sorted(rows_out, key=lambda r: (r[0], r[1])):
        if (row[0], row[1]) not in seen:
            seen.add((row[0], row[1]))
            unique.append(row)
    return unique


def export(clip_dir: Path, state: dict) -> dict:
    clip_dir = clip_dir.resolve()
    rows = ground_truth_rows(clip_dir, state)
    out = clip_dir / "ground_truth.zip"
    write_cvat_draft(rows, out)
    return {"path": str(out), "people": len({r[1] for r in rows}), "boxes": len(rows)}


class _Handler(BaseHTTPRequestHandler):
    clip_dir: Path
    lock = threading.Lock()

    def log_message(self, *_args) -> None:  # keep the terminal quiet
        pass

    def _send(self, body: bytes, content_type: str, status: int = HTTPStatus.OK) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, value, status: int = HTTPStatus.OK) -> None:
        self._send(json.dumps(value).encode(), "application/json", status)

    def do_GET(self) -> None:
        review = _review_dir(self.clip_dir)
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._send(PAGE.read_bytes(), "text/html; charset=utf-8")
        elif path == "/tracks.json":
            self._send((review / "tracks.json").read_bytes(), "application/json")
        elif path == "/state":
            state_path = review / "state.json"
            state = json.loads(state_path.read_text()) if state_path.is_file() else {}
            self._json(state)
        elif path.startswith("/photos/") and "/.." not in path and path.endswith(".jpg"):
            photo = review / path.lstrip("/")
            if photo.is_file():
                self._send(photo.read_bytes(), "image/jpeg")
            else:
                self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)
        else:
            self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", 0))
        try:
            state = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            self._json({"error": "bad json"}, HTTPStatus.BAD_REQUEST)
            return
        with self.lock:
            (_review_dir(self.clip_dir) / "state.json").write_text(json.dumps(state, indent=1))
            if self.path == "/state":
                self._json({"saved": True})
            elif self.path == "/export":
                try:
                    self._json(export(self.clip_dir, state))
                except (OSError, ValueError, KeyError) as exc:  # show it in the page
                    self._json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
            else:
                self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)


def serve(clip_dir: Path, port: int = 8765, open_browser: bool = True) -> None:
    clip_dir = clip_dir.resolve()
    build(clip_dir)
    handler = type("Handler", (_Handler,), {"clip_dir": clip_dir})
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"Review page: {url}  (Ctrl+C to stop; decisions are saved as you go)", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
