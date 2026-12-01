from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, model_validator

from ai.contracts.api import LiveLabelDefault, LiveLabelsResponse, VocabularyResponse
from ai.contracts.errors import PackageError
from ai.contracts.packages import LiveLabel

REGISTRY_PATH = Path(__file__).with_name("live_events.v1.yaml")


class Vocabulary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    labels: list[str]


class Registry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vocabulary: Vocabulary
    labels: list[LiveLabelDefault]

    @model_validator(mode="after")
    def require_five_labels(self) -> "Registry":
        names = [label.name for label in self.labels]
        if len(names) != len(set(names)) or set(names) != {label.value for label in LiveLabel}:
            raise ValueError("registry must define each of the five live labels exactly once")
        return self


@lru_cache(maxsize=1)
def load_registry() -> Registry:
    return Registry.model_validate(yaml.safe_load(REGISTRY_PATH.read_text(encoding="utf-8")))


def get_label(name: str) -> LiveLabelDefault:
    for label in load_registry().labels:
        if label.name == name:
            return label
    raise PackageError("VALIDATION_FAILED", "unknown live label")


def get_vocabulary() -> VocabularyResponse:
    return VocabularyResponse(data={"labels": load_registry().vocabulary.labels})


def get_live_labels() -> LiveLabelsResponse:
    return LiveLabelsResponse(data={"labels": load_registry().labels})
