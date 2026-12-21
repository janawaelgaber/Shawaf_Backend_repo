"""Person attribute adapter with the shared adapter interface (sections 2, 6 and 7).

    adapter = AttributesAdapter()
    adapter.load("configs/production.optimized.yaml")
    envelope = adapter.predict(CropBatch(windows, evidence, images), context)

One entity window per tracklet; the adapter summarizes the window's crops (median of per-crop
probabilities, then per-attribute thresholds tuned on UPAR validation data). Values it cannot
support are written with visibility "insufficient" and value/score null: unknown, never "absent".
It never writes false: glasses, hats, bags and backpacks are reported only when seen.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID

from shawaf_detection.config import PipelineConfig
from shawaf_detection.contracts import PipelineError, Producer, StageEnvelope, StageStatus
from shawaf_detection.integration.tracking import _config
from shawaf_detection.integration.types import AdapterContext, CropBatch


class AttributesAdapter:
    stage = "attributes"
    config_version = "attributes-v1"

    def __init__(self) -> None:
        self.config: PipelineConfig | None = None

    def load(self, config: PipelineConfig | str | Path, device: str | None = None) -> None:
        self.config = _config(config, device)
        self._adapter(UUID(int=0), Path(".")).load()

    def _adapter(self, processing_run_id: UUID, crop_root: Path):
        from shawaf_detection.adapters.person_attributes import PersonAttributeAdapter

        assert self.config is not None
        return PersonAttributeAdapter(
            self.config.attributes,
            artifact_dir=crop_root,
            processing_run_id=processing_run_id,
            device=self.config.device,
        )

    def predict(self, batch: CropBatch, context: AdapterContext) -> dict[str, Any]:
        """The attributes stage envelope. No windows: completed with no records."""
        from shawaf_detection.adapters.person_attributes import PersonAttributeAdapter

        if self.config is None:
            raise RuntimeError("load() first")
        producer = Producer(
            model_name=PersonAttributeAdapter.name,
            model_version=PersonAttributeAdapter.version,
            config_version=self.config_version,
        )
        records: list[dict] = []
        error = None
        try:
            if batch.windows:
                adapter = self._adapter(context.processing_run_id, Path(batch.crop_root or "."))
                adapter.load()
                records = [
                    record.model_dump(mode="json")
                    for record in adapter.predict(batch.evidence, windows=batch.windows, images=batch.images)
                ]
        except Exception as exc:  # noqa: BLE001 - reported as the failed stage envelope
            records = []
            error = PipelineError(
                code="ATTRIBUTES_FAILED", message=f"{exc.__class__.__name__}: {exc}", retryable=False
            )
        return StageEnvelope(
            schema_version=context.schema_version,
            job_id=context.job_id,
            video_id=context.video_id,
            processing_run_id=context.processing_run_id,
            stage="attributes",
            producer=producer,
            status=StageStatus.FAILED if error else StageStatus.COMPLETED,
            records=records,
            error=error,
        ).model_dump(mode="json")

    def close(self) -> None:
        self.config = None
