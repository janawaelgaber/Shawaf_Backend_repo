from enum import Enum
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_serializer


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


def _ordered_box(box: list[float]) -> list[float]:
    if not (box[0] < box[2] and box[1] < box[3]):
        raise ValueError("box must satisfy x1 < x2 and y1 < y2")
    return box


# 09 §6 names `boxes: list[Box]`, "normalized 0..1", without defining Box. This is the AI team's own
# box JSON (vendor/detection shawaf_detection/contracts.py, BoundingBox): [x1, y1, x2, y2], four
# finite numbers with 0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1, relative to the frame.
Box = Annotated[
    list[Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]],
    Field(min_length=4, max_length=4),
    AfterValidator(_ordered_box),
]


class Detection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    camera_id: UUID
    label: LiveLabel
    score: float = Field(ge=0, le=1)
    frame_index: int = Field(ge=0)
    # Optional (09 §6). A detection that carries valid boxes is kept; an invalid box fails the
    # whole detection, like any other field. Never forwarded in the live callback (02, SCRUM-90).
    boxes: list[Box] = Field(default_factory=list)

    @model_serializer(mode="wrap")
    def _omit_empty_boxes(self, handler):
        # With no boxes the detection stays the four fields of SCRUM-137.
        data = handler(self)
        if not self.boxes:
            data.pop("boxes", None)
        return data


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
