from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from ai.contracts.packages import SearchHits


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    search_id: UUID
    organization_id: UUID
    query_text: str
    authorized_video_ids: list[UUID]
    identity_reference: str | None = None
    include_tentative: Literal[True] = True
    limit: int = Field(default=10, ge=1)


class SearchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: SearchHits


class VocabularyData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    labels: list[str]


class VocabularyResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: VocabularyData


class LiveLabelDefault(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    min_score: float = Field(ge=0, le=1)
    min_duration_ms: int = Field(ge=0)
    cooldown_s: int = Field(ge=0)


class LiveLabelsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    labels: list[LiveLabelDefault]


class LiveLabelsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: LiveLabelsData
