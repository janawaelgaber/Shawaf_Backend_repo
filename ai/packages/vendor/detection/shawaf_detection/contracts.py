from __future__ import annotations

import math
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_serializer, model_validator

FiniteFloat = Annotated[float, Field(allow_inf_nan=False)]
NormalizedFloat = Annotated[FiniteFloat, Field(ge=0.0, le=1.0)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class StageStatus(StrEnum):
    COMPLETED = "completed"
    COMPLETED_WITH_WARNINGS = "completed_with_warnings"
    FAILED = "failed"
    SKIPPED = "skipped"


class RunStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    COMPLETED_WITH_WARNINGS = "completed_with_warnings"
    FAILED = "failed"


class ObservationSource(StrEnum):
    DETECTED = "detected"
    PREDICTED = "predicted"


class Visibility(StrEnum):
    SUFFICIENT = "sufficient"
    INSUFFICIENT = "insufficient"
    OCCLUDED = "occluded"


class BoundingBox(StrictModel):
    """Normalized box. JSON form (shared architecture v1.0): ``[x1, y1, x2, y2]``, four finite
    numbers with 0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1, relative to the original frame."""

    x1: NormalizedFloat
    y1: NormalizedFloat
    x2: NormalizedFloat
    y2: NormalizedFloat

    @model_validator(mode="before")
    @classmethod
    def from_list(cls, value: Any) -> Any:
        if isinstance(value, (list, tuple)):
            if len(value) != 4:
                raise ValueError("bbox must be [x1, y1, x2, y2]")
            return dict(zip(("x1", "y1", "x2", "y2"), value, strict=True))
        return value

    @model_validator(mode="after")
    def ordered(self) -> BoundingBox:
        if not self.x1 < self.x2 or not self.y1 < self.y2:
            raise ValueError("bbox must satisfy x1 < x2 and y1 < y2")
        return self

    @model_serializer(mode="plain")
    def to_list(self) -> list[float]:
        return [self.x1, self.y1, self.x2, self.y2]

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema: Any, handler: Any) -> dict[str, Any]:
        number = {"type": "number", "minimum": 0.0, "maximum": 1.0}
        return {
            "title": "BoundingBox",
            "description": "[x1, y1, x2, y2] normalized to the original frame, x1 < x2, y1 < y2",
            "type": "array",
            "prefixItems": [number, number, number, number],
            "items": False,
            "minItems": 4,
            "maxItems": 4,
        }

    def as_list(self) -> list[float]:
        return [self.x1, self.y1, self.x2, self.y2]


class Producer(StrictModel):
    model_name: str = Field(min_length=1)
    model_version: str = Field(min_length=1)
    config_version: str = Field(min_length=1)


class PipelineWarning(StrictModel):
    code: str = Field(min_length=1)
    message: str = Field(min_length=1)
    affected_ids: list[str] = Field(default_factory=list)


class PipelineError(StrictModel):
    code: str = Field(min_length=1)
    message: str = Field(min_length=1)
    retryable: bool


class VideoMetadata(StrictModel):
    video_id: UUID
    camera_id: str = Field(min_length=1)
    media_ref: str = Field(min_length=1)
    duration_ms: int = Field(gt=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    recorded_start_utc: datetime | None = None


class FrameMetadata(StrictModel):
    video_id: UUID
    processing_run_id: UUID
    frame_index: int = Field(ge=0)
    timestamp_ms: int = Field(ge=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)


class DetectionRecord(StrictModel):
    record_type: Literal["detection"] = "detection"
    detection_id: UUID
    frame_index: int = Field(ge=0)
    timestamp_ms: int = Field(ge=0)
    object_label: Literal["person"] = "person"
    bbox: BoundingBox
    detection_score: NormalizedFloat
    score_type: Literal["detector_confidence"] = "detector_confidence"
    native_class_id: int = Field(ge=0)


class TrackedObservation(StrictModel):
    timestamp_ms: int = Field(ge=0)
    bbox: BoundingBox
    detection_score: NormalizedFloat | None
    observation_source: ObservationSource
    source_detection_id: UUID | None = None


class TrackletRecord(StrictModel):
    record_type: Literal["tracklet"] = "tracklet"
    tracklet_id: UUID
    camera_id: str = Field(min_length=1)
    object_label: Literal["person"] = "person"
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    observations_ref: str = Field(min_length=1)

    @model_validator(mode="after")
    def valid_interval(self) -> TrackletRecord:
        if self.start_ms >= self.end_ms:
            raise ValueError("tracklet interval must be nonempty")
        return self


class EvidenceAsset(StrictModel):
    evidence_id: UUID
    kind: Literal["image_crop", "image_frame", "video_interval"]
    media_ref: str = Field(min_length=1)
    timestamp_ms: int | None = Field(default=None, ge=0)
    start_ms: int | None = Field(default=None, ge=0)
    end_ms: int | None = Field(default=None, gt=0)
    tracklet_id: UUID | None = None
    bbox: BoundingBox | None = None

    @model_validator(mode="after")
    def valid_time_shape(self) -> EvidenceAsset:
        if self.kind in {"image_crop", "image_frame"}:
            if self.timestamp_ms is None or self.start_ms is not None or self.end_ms is not None:
                raise ValueError("image evidence requires timestamp_ms only")
        else:
            if self.timestamp_ms is not None or self.start_ms is None or self.end_ms is None:
                raise ValueError("interval evidence requires start_ms and end_ms")
            if self.start_ms >= self.end_ms:
                raise ValueError("evidence interval must be nonempty")
        return self


class WindowRecord(StrictModel):
    """Analysis window (owned by integration in the shared architecture, section 6). The reference
    pipeline makes one entity window per tracklet that has evidence, for the attribute adapter."""

    window_id: UUID
    kind: Literal["entity", "scene"]
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    target_tracklet_id: UUID | None
    visible_tracklet_ids: list[UUID] = Field(default_factory=list)
    video_ref: str = Field(min_length=1)
    evidence_ids: list[UUID] = Field(default_factory=list)

    @model_validator(mode="after")
    def consistent(self) -> WindowRecord:
        if self.start_ms >= self.end_ms:
            raise ValueError("window interval must be nonempty")
        if (self.kind == "entity") != (self.target_tracklet_id is not None):
            raise ValueError("an entity window needs target_tracklet_id, a scene window null")
        return self


class AttributeRecord(StrictModel):
    record_type: Literal["attribute"] = "attribute"
    attribute_id: UUID
    window_id: UUID
    tracklet_id: UUID
    support_start_ms: int = Field(ge=0)
    support_end_ms: int = Field(gt=0)
    name: str = Field(min_length=1)
    value: str | bool | FiniteFloat | None
    visibility: Visibility
    score: FiniteFloat | None = None
    score_type: str | None = None
    evidence_ids: list[UUID] = Field(min_length=1)

    @model_validator(mode="after")
    def consistent(self) -> AttributeRecord:
        if self.support_start_ms >= self.support_end_ms:
            raise ValueError("attribute interval must be nonempty")
        if (self.score is None) != (self.score_type is None):
            raise ValueError("score and score_type must both be set or both be null")
        return self


class StageEnvelope(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    job_id: UUID
    video_id: UUID
    processing_run_id: UUID
    stage: Literal["detection", "tracking", "attributes", "evidence"]
    producer: Producer
    status: StageStatus
    records: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[PipelineWarning] = Field(default_factory=list)
    error: PipelineError | None = None

    @model_validator(mode="after")
    def valid_outcome(self) -> StageEnvelope:
        if self.status == StageStatus.FAILED and self.error is None:
            raise ValueError("failed stage requires error")
        if self.status != StageStatus.FAILED and self.error is not None:
            raise ValueError("only failed stage may contain error")
        if self.status == StageStatus.FAILED and self.records:
            raise ValueError("failed stage must not publish partial records")
        return self


class RunManifest(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    pipeline_version: str = Field(min_length=1)
    job_id: UUID
    video_id: UUID
    processing_run_id: UUID
    status: RunStatus
    started_at: datetime
    completed_at: datetime | None = None
    video: VideoMetadata | None = None
    stages: dict[str, StageStatus] = Field(default_factory=dict)
    configuration_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    model_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    error: PipelineError | None = None


def utc_now() -> datetime:
    return datetime.now(UTC)


def ensure_finite_vector(values: list[float]) -> None:
    if any(not math.isfinite(value) for value in values):
        raise ValueError("all vector values must be finite")
