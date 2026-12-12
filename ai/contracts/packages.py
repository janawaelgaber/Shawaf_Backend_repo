from enum import Enum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class PackageMode(str, Enum):
    UNCONNECTED = "unconnected"
    REAL = "real"


class IndexStatus(str, Enum):
    COMPLETED = "completed"
    FAILED = "failed"


class LiveLabel(str, Enum):
    FIGHT = "fight"
    FALL = "fall"
    RUNNING = "running"
    CROWD_FORMATION = "crowd_formation"
    FIRE = "fire"


class IndexResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: IndexStatus
    error: str | None = None
    video_id: UUID


class SearchHit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    video_id: UUID
    match_start_ms: int = Field(ge=0)
    match_end_ms: int = Field(ge=0)
    score: float


class SearchHits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hits: list[SearchHit]


class Detection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    camera_id: UUID
    label: LiveLabel
    score: float = Field(ge=0, le=1)
    frame_index: int = Field(ge=0)


class DetectionList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    detections: list[Detection]


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    version: str
    hash: str
    input_schema: str
    output_schema: str


class PackageModeStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: PackageMode
    index: str
    search: str
    events: str
