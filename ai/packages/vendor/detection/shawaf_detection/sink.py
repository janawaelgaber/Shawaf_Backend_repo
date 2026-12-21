from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterable

from pydantic import BaseModel


def _jsonable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return value


class LocalArtifactSink:
    """Filesystem implementation of the future persistence boundary."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.envelopes = root / "envelopes"
        self.detections = root / "detections"
        self.observations = root / "observations"
        self.evidence = root / "evidence"

    def initialize(self) -> None:
        for path in (self.root, self.envelopes, self.detections, self.observations, self.evidence):
            path.mkdir(parents=True, exist_ok=True)

    def write_json(self, relative_path: str | Path, value: Any) -> Path:
        path = self.root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(_jsonable(value), indent=2, sort_keys=True, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, path)
        return path

    def write_jsonl(self, relative_path: str | Path, values: Iterable[Any]) -> Path:
        path = self.root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        with temporary.open("w", encoding="utf-8") as handle:
            for value in values:
                handle.write(json.dumps(_jsonable(value), sort_keys=True) + "\n")
        os.replace(temporary, path)
        return path


class JsonlStream:
    def __init__(self, final_path: Path) -> None:
        self.final_path = final_path
        self.temporary_path = final_path.with_suffix(final_path.suffix + ".tmp")
        final_path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = self.temporary_path.open("w", encoding="utf-8")
        self._committed = False

    def append(self, value: Any) -> None:
        self._handle.write(json.dumps(_jsonable(value), sort_keys=True) + "\n")

    def commit(self) -> None:
        self._handle.flush()
        os.fsync(self._handle.fileno())
        self._handle.close()
        os.replace(self.temporary_path, self.final_path)
        self._committed = True

    def abort(self) -> None:
        if not self._handle.closed:
            self._handle.close()
        self.temporary_path.unlink(missing_ok=True)

    def __enter__(self) -> "JsonlStream":
        return self

    def __exit__(self, exc_type: object, *_: object) -> None:
        if exc_type is None:
            self.commit()
        else:
            self.abort()

