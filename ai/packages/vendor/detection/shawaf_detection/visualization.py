from __future__ import annotations

import json
from collections import defaultdict
from fractions import Fraction
from pathlib import Path
from uuid import UUID

import av
import cv2
import numpy as np

from shawaf_detection.contracts import AttributeRecord, TrackedObservation, TrackletRecord

_MILLISECOND = Fraction(1, 1000)


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _color(tracklet_id: str) -> tuple[int, int, int]:
    value = UUID(tracklet_id).int
    return (64 + value % 160, 64 + (value >> 8) % 160, 64 + (value >> 16) % 160)


def _attribute_text(records: list[AttributeRecord]) -> tuple[str, str]:
    values = {record.name: record.value for record in records if record.value is not None}
    line1 = "  ".join(
        value
        for value in (
            f"upper: {values['upper_clothing_color']}" if 'upper_clothing_color' in values else "",
            f"lower: {values['lower_clothing_color']}" if 'lower_clothing_color' in values else "",
        )
        if value
    )
    clothing = []
    if values.get("upper_clothing_type"):
        clothing.append(str(values["upper_clothing_type"]).replace("_", " "))
    if values.get("lower_clothing_type"):
        clothing.append(str(values["lower_clothing_type"]).replace("_", " "))
    for key, label in (
        ("head_covering_type", "hat"),
        ("glasses_type", "glasses"),
        ("carrying_backpack", "backpack"),
        ("carrying_bag", "bag"),
    ):
        if values.get(key):
            clothing.append(label)
    return line1 or "appearance unknown", " | ".join(clothing) or "no extra attribute"


def _fit_text(text: str, max_width: int, scale: float, thickness: int = 1) -> str:
    fitted = text
    while fitted and cv2.getTextSize(
        fitted, cv2.FONT_HERSHEY_SIMPLEX, scale, thickness
    )[0][0] > max_width:
        fitted = fitted[:-1]
    if fitted != text and len(fitted) > 3:
        fitted = fitted[:-3] + "..."
    return fitted


class RunVisualization:
    def __init__(self, artifact_dir: Path, video_path: Path) -> None:
        self.artifact_dir = artifact_dir
        self.video_path = video_path
        self.output_dir = artifact_dir / "visualization"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        tracking = _load_json(artifact_dir / "envelopes/tracking.json")
        attributes = _load_json(artifact_dir / "envelopes/attributes.json")
        self.tracklets = [TrackletRecord.model_validate(item) for item in tracking["records"]]
        self.attributes_by_tracklet: dict[str, list[AttributeRecord]] = defaultdict(list)
        for raw in attributes["records"]:
            record = AttributeRecord.model_validate(raw)
            self.attributes_by_tracklet[str(record.tracklet_id)].append(record)
        self.observations_by_time: dict[int, list[tuple[str, TrackedObservation]]] = defaultdict(list)
        self.observation_count: dict[str, int] = {}
        for tracklet in self.tracklets:
            tracklet_id = str(tracklet.tracklet_id)
            path = artifact_dir / tracklet.observations_ref
            count = 0
            for line in path.read_text(encoding="utf-8").splitlines():
                observation = TrackedObservation.model_validate_json(line)
                self.observations_by_time[observation.timestamp_ms].append((tracklet_id, observation))
                count += 1
            self.observation_count[tracklet_id] = count

    def render_video(self, output_name: str = "annotated-tracking.mp4") -> Path:
        destination = self.output_dir / output_name
        with av.open(str(self.video_path)) as source, av.open(str(destination), "w") as target:
            input_stream = source.streams.video[0]
            rate = input_stream.average_rate or 30
            output_stream = target.add_stream("libx264", rate=rate)
            output_stream.width = input_stream.codec_context.width
            output_stream.height = input_stream.codec_context.height
            output_stream.pix_fmt = "yuv420p"
            # Millisecond timestamps for the stream and the encoder. With the encoder at 1/rate,
            # variable-frame-rate sources (e.g. 630/29 fps) put two frames on one tick and the
            # muxer rejects the duplicate ("Invalid argument").
            output_stream.time_base = _MILLISECOND
            output_stream.codec_context.time_base = _MILLISECOND
            output_stream.options = {"crf": "22", "preset": "veryfast"}
            last_ms = -1
            for frame in source.decode(input_stream):
                if frame.pts is None or frame.time_base is None:
                    continue
                timestamp_ms = round(float(frame.pts * frame.time_base) * 1000)
                if timestamp_ms <= last_ms:
                    continue
                last_ms = timestamp_ms
                image = frame.to_ndarray(format="bgr24")
                height, width = image.shape[:2]
                for tracklet_id, observation in self.observations_by_time.get(timestamp_ms, []):
                    box = observation.bbox
                    x1, y1 = int(box.x1 * width), int(box.y1 * height)
                    x2, y2 = int(box.x2 * width), int(box.y2 * height)
                    color = _color(tracklet_id)
                    thickness = 2 if observation.observation_source == "detected" else 1
                    cv2.rectangle(image, (x1, y1), (x2, y2), color, thickness)
                    first, second = _attribute_text(self.attributes_by_tracklet.get(tracklet_id, []))
                    labels = [f"ID {tracklet_id[:8]}  {first}", second]
                    font_scale = 0.48
                    line_height = 20
                    label_width = min(
                        width - x1,
                        max(cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, font_scale, 1)[0][0]
                            for label in labels) + 12,
                    )
                    top = max(0, y1 - line_height * len(labels) - 4)
                    cv2.rectangle(
                        image,
                        (x1, top),
                        (x1 + label_width, y1),
                        color,
                        cv2.FILLED,
                    )
                    for index, label in enumerate(labels):
                        clipped = _fit_text(label, label_width - 8, font_scale)
                        cv2.putText(
                            image,
                            clipped,
                            (x1 + 5, top + 15 + index * line_height),
                            cv2.FONT_HERSHEY_SIMPLEX,
                            font_scale,
                            (20, 20, 20),
                            1,
                            cv2.LINE_AA,
                        )
                cv2.putText(
                    image,
                    f"SHAWAF  |  {timestamp_ms / 1000:.1f}s  |  tracks: {len(self.observations_by_time.get(timestamp_ms, []))}",
                    (24, 38),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.8,
                    (255, 255, 255),
                    2,
                    cv2.LINE_AA,
                )
                encoded_frame = av.VideoFrame.from_ndarray(image, format="bgr24")
                encoded_frame.pts = timestamp_ms
                encoded_frame.time_base = _MILLISECOND
                for packet in output_stream.encode(encoded_frame):
                    target.mux(packet)
            for packet in output_stream.encode():
                target.mux(packet)
        return destination

    def render_summary(self, output_name: str = "tracklet-attribute-summary.jpg") -> Path:
        destination = self.output_dir / output_name
        selected = sorted(
            self.tracklets,
            key=lambda item: self.observation_count.get(str(item.tracklet_id), 0),
            reverse=True,
        )[:12]
        canvas = np.full((1080, 1600, 3), 245, dtype=np.uint8)
        cv2.putText(
            canvas,
            "SHAWAF Person Tracking and Attributes",
            (55, 65),
            cv2.FONT_HERSHEY_SIMPLEX,
            1.25,
            (25, 25, 25),
            3,
            cv2.LINE_AA,
        )
        cv2.putText(
            canvas,
            "Representative longest tracklets from the processed video",
            (58, 101),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.65,
            (90, 90, 90),
            1,
            cv2.LINE_AA,
        )
        card_width, card_height = 370, 285
        for index, tracklet in enumerate(selected):
            row, column = divmod(index, 4)
            left, top = 45 + column * 390, 130 + row * 310
            cv2.rectangle(
                canvas, (left, top), (left + card_width, top + card_height), (220, 220, 220), 1
            )
            tracklet_id = str(tracklet.tracklet_id)
            crop_dir = self.artifact_dir / "evidence/crops" / tracklet_id
            crops = sorted(crop_dir.glob("*.jpg"))
            crop = cv2.imread(str(crops[len(crops) // 2])) if crops else None
            if crop is not None:
                target_height, target_width = 175, 135
                scale = min(target_width / crop.shape[1], target_height / crop.shape[0])
                resized = cv2.resize(
                    crop,
                    (max(1, int(crop.shape[1] * scale)), max(1, int(crop.shape[0] * scale))),
                )
                x = left + 12 + (target_width - resized.shape[1]) // 2
                y = top + 12 + (target_height - resized.shape[0]) // 2
                canvas[y : y + resized.shape[0], x : x + resized.shape[1]] = resized
            first, second = _attribute_text(self.attributes_by_tracklet.get(tracklet_id, []))
            appearance_lines = first.split("  ")
            texts = [
                f"Track {tracklet_id[:8]}",
                f"{tracklet.start_ms / 1000:.1f}s - {tracklet.end_ms / 1000:.1f}s",
                *appearance_lines,
                second,
            ]
            for line_index, text in enumerate(texts):
                scale = 0.48 if line_index > 1 else 0.58
                cv2.putText(
                    canvas,
                    _fit_text(text, card_width - 170, scale),
                    (left + 158, top + 35 + line_index * 28),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    scale,
                    (30, 30, 30),
                    1,
                    cv2.LINE_AA,
                )
            cv2.putText(
                canvas,
                f"observations: {self.observation_count.get(tracklet_id, 0)}",
                (left + 14, top + card_height - 18),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.48,
                (80, 80, 80),
                1,
                cv2.LINE_AA,
            )
        if not cv2.imwrite(str(destination), canvas, [cv2.IMWRITE_JPEG_QUALITY, 94]):
            raise RuntimeError(f"failed to write {destination}")
        return destination

