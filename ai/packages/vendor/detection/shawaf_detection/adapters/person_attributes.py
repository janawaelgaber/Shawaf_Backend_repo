from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from uuid import UUID, uuid5

import numpy as np
from PIL import Image

from shawaf_detection.config import AttributeConfig
from shawaf_detection.contracts import AttributeRecord, EvidenceAsset, Visibility, WindowRecord
from shawaf_detection.windows import entity_window_id


class PersonAttributeAdapter:
    """ConvNeXt UPAR adapter restricted to architecture-approved visible attributes."""

    name = "upar-convnext-person-attributes"
    version = "1"
    available = True

    def __init__(
        self,
        config: AttributeConfig,
        *,
        artifact_dir: Path,
        processing_run_id: UUID,
        device: str,
    ) -> None:
        self.config = config
        self.artifact_dir = artifact_dir
        self.processing_run_id = processing_run_id
        self.device_name = device
        self._torch = None
        self._model = None
        self._attributes: list[str] = []
        self._thresholds: np.ndarray | None = None
        self._image_size = (256, 128)

    def load(self) -> None:
        import timm
        import torch
        from torch import nn

        class AttributeModel(nn.Module):
            def __init__(self, model_name: str, count: int) -> None:
                super().__init__()
                self.backbone = timm.create_model(
                    model_name, pretrained=False, num_classes=0, global_pool="avg"
                )
                self.head = nn.Sequential(
                    nn.LayerNorm(self.backbone.num_features),
                    nn.Dropout(0.20),
                    nn.Linear(self.backbone.num_features, count),
                )

            def forward(self, value):
                return self.head(self.backbone(value))

        if not self.config.model_path.is_file():
            raise FileNotFoundError(self.config.model_path)

        def build():
            checkpoint = torch.load(self.config.model_path, map_location="cpu", weights_only=False)
            attributes = list(checkpoint["attributes"])
            model = AttributeModel(checkpoint["model_name"], len(attributes))
            model.load_state_dict(checkpoint["model"])
            model.to(torch.device(self.device_name)).eval()
            return (
                model,
                attributes,
                np.asarray(checkpoint["thresholds"], dtype=np.float32),
                tuple(int(value) for value in checkpoint["image_size"]),
            )

        from shawaf_detection.model_cache import cached

        key = ("attributes", str(self.config.model_path.resolve()), self.device_name)
        model, attributes, thresholds, image_size = cached(key, build)
        self._attributes = list(attributes)
        self._thresholds = thresholds
        self._image_size = image_size
        self._torch = torch
        self._model = model

    def _tensor(self, source: Path | np.ndarray):
        """A crop from a JPEG file, or an in-memory BGR array (as decoded by OpenCV/PyAV)."""
        if isinstance(source, np.ndarray):
            image = Image.fromarray(np.ascontiguousarray(source[:, :, ::-1]))
        else:
            image = Image.open(source)
        image = image.convert("RGB").resize(
            (self._image_size[1], self._image_size[0]), Image.Resampling.BILINEAR
        )
        array = np.asarray(image, dtype=np.float32) / 255.0
        array = (array - np.asarray([0.485, 0.456, 0.406])) / np.asarray(
            [0.229, 0.224, 0.225]
        )
        return self._torch.from_numpy(array.transpose(2, 0, 1).astype(np.float32))

    def _aggregate(self, values: np.ndarray) -> np.ndarray:
        if self.config.aggregation == "mean":
            return values.mean(axis=0)
        if self.config.aggregation == "median":
            return np.median(values, axis=0)
        raise ValueError("attributes.aggregation must be 'mean' or 'median'")

    def predict(
        self,
        evidence: list[EvidenceAsset],
        windows: list[WindowRecord] | None = None,
        images: dict[UUID, np.ndarray] | None = None,
    ) -> list[AttributeRecord]:
        """Attributes per tracklet from its crops. ``windows``: the entity windows to summarize in
        (one per tracklet; crops outside a window's evidence_ids are not used). Without windows,
        one window per tracklet spans its crops (same IDs as build_entity_windows). ``images``:
        crops in memory by evidence_id (BGR); otherwise read from artifact_dir / media_ref."""
        if self._model is None or self._torch is None or self._thresholds is None:
            raise RuntimeError("attribute model is not loaded")
        usable = [item for item in evidence if item.kind == "image_crop" and item.tracklet_id]
        by_tracklet = None
        if windows is not None:
            by_tracklet = {w.target_tracklet_id: w for w in windows if w.kind == "entity"}
            usable = [
                item
                for item in usable
                if item.tracklet_id in by_tracklet
                and item.evidence_id in set(by_tracklet[item.tracklet_id].evidence_ids)
            ]
        images = images or {}
        probabilities: list[np.ndarray] = []
        with self._torch.inference_mode():
            for start in range(0, len(usable), self.config.batch_size):
                chunk = usable[start : start + self.config.batch_size]
                batch = self._torch.stack(
                    [
                        self._tensor(
                            images[item.evidence_id]
                            if item.evidence_id in images
                            else self.artifact_dir / item.media_ref
                        )
                        for item in chunk
                    ]
                ).to(self.device_name)
                probabilities.extend(self._model(batch).sigmoid().cpu().numpy())
        grouped: dict[UUID, list[tuple[EvidenceAsset, np.ndarray]]] = defaultdict(list)
        for item, probability in zip(usable, probabilities, strict=True):
            grouped[item.tracklet_id].append((item, probability))
        return [
            record
            for tracklet, rows in grouped.items()
            for record in self._records(tracklet, rows, (by_tracklet or {}).get(tracklet))
        ]

    def _records(
        self,
        tracklet_id: UUID,
        rows: list[tuple[EvidenceAsset, np.ndarray]],
        window: WindowRecord | None = None,
    ) -> list[AttributeRecord]:
        scores = self._aggregate(np.stack([row[1] for row in rows]))
        index = {name: position for position, name in enumerate(self._attributes)}
        evidence_ids = [row[0].evidence_id for row in rows]
        times = [row[0].timestamp_ms for row in rows if row[0].timestamp_ms is not None]
        if window is not None:
            start_ms, end_ms, window_id = window.start_ms, window.end_ms, window.window_id
        else:
            start_ms, end_ms = min(times), max(times) + 1
            window_id = entity_window_id(self.processing_run_id, tracklet_id, start_ms, end_ms)
        output: list[AttributeRecord] = []

        def add(name: str, value, score: float | None, visibility=Visibility.SUFFICIENT):
            output.append(
                AttributeRecord(
                    attribute_id=uuid5(window_id, f"{name}:{value}"),
                    window_id=window_id,
                    tracklet_id=tracklet_id,
                    support_start_ms=start_ms,
                    support_end_ms=end_ms,
                    name=name,
                    value=value,
                    visibility=visibility,
                    score=score,
                    score_type="aggregated_sigmoid_probability" if score is not None else None,
                    evidence_ids=evidence_ids,
                )
            )

        def categorical(prefix: str, output_name: str):
            candidates = [(name, index[name]) for name in self._attributes if name.startswith(prefix)]
            name, position = max(candidates, key=lambda pair: scores[pair[1]])
            score = float(scores[position])
            value = name.removeprefix(prefix).lower().replace("grey", "gray")
            if score >= float(self._thresholds[position]) and value != "other":
                add(output_name, value, score)
            else:
                add(output_name, None, None, Visibility.INSUFFICIENT)

        categorical("UpperBody-Color-", "upper_clothing_color")
        categorical("LowerBody-Color-", "lower_clothing_color")

        upper_position = index["UpperBody-Length-Short"]
        upper_score = float(scores[upper_position])
        if upper_score >= float(self._thresholds[upper_position]):
            add("upper_clothing_type", "short_sleeve", upper_score)
        else:
            add("upper_clothing_type", None, None, Visibility.INSUFFICIENT)
        lower_names = ["LowerBody-Type-Trousers&Shorts", "LowerBody-Type-Skirt&Dress"]
        lower_name = max(lower_names, key=lambda name: scores[index[name]])
        lower_position = index[lower_name]
        lower_score = float(scores[lower_position])
        lower_value = "trousers_or_shorts" if "Trousers" in lower_name else "skirt_or_dress"
        if lower_score >= float(self._thresholds[lower_position]):
            add("lower_clothing_type", lower_value, lower_score)
        else:
            add("lower_clothing_type", None, None, Visibility.INSUFFICIENT)

        optional = {
            "Accessory-Hat": ("head_covering_type", "hat"),
            "Accessory-Glasses-Normal": ("glasses_type", "normal"),
            "Accessory-Glasses-Sun": ("glasses_type", "sunglasses"),
            "Accessory-Backpack": ("carrying_backpack", True),
            "Accessory-Bag": ("carrying_bag", True),
        }
        for source, (name, value) in optional.items():
            position = index[source]
            score = float(scores[position])
            if score >= float(self._thresholds[position]):
                add(name, value, score)
        return output

    def close(self) -> None:
        self._model = None
        self._torch = None
