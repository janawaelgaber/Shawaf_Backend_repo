"""SCRUM-20: one manifest per package, shaped { name, version, hash, input_schema, output_schema }."""

import json
import re

import pytest
from pydantic import ValidationError

from ai.contracts.errors import PackageError
from ai.contracts.packages import Manifest
from ai.pipeline.validation import MANIFEST_DIR, PACKAGE_NAMES, load_manifest

from conftest import AI_DIR

MANIFEST_FIELDS = {"name", "version", "hash", "input_schema", "output_schema"}


def test_there_is_one_manifest_per_package():
    assert PACKAGE_NAMES == ("index", "search", "events")
    assert sorted(path.stem for path in MANIFEST_DIR.glob("*.json")) == sorted(PACKAGE_NAMES)


@pytest.mark.parametrize("name", ["index", "search", "events"])
def test_manifest_loads_with_exactly_the_five_fields(name):
    raw = json.loads((MANIFEST_DIR / f"{name}.json").read_text(encoding="utf-8"))
    assert set(raw) == MANIFEST_FIELDS

    manifest = load_manifest(name)
    assert isinstance(manifest, Manifest)
    assert manifest.name == name
    assert manifest.model_dump() == raw


@pytest.mark.parametrize("name", ["index", "search", "events"])
def test_manifest_values_are_strings_in_the_agreed_format(name):
    manifest = load_manifest(name)
    assert manifest.input_schema == f"{name}.input.v1"
    assert manifest.output_schema == f"{name}.output.v1"
    assert re.fullmatch(r"\d+\.\d+\.\d+", manifest.version)
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", manifest.hash)


def test_manifest_model_rejects_an_extra_field():
    raw = json.loads((MANIFEST_DIR / "index.json").read_text(encoding="utf-8"))
    with pytest.raises(ValidationError):
        Manifest.model_validate({**raw, "entrypoint": "vendor/index.py"})


def test_manifest_model_rejects_a_missing_field():
    raw = json.loads((MANIFEST_DIR / "index.json").read_text(encoding="utf-8"))
    del raw["hash"]
    with pytest.raises(ValidationError):
        Manifest.model_validate(raw)


def test_unknown_manifest_is_models_not_connected():
    with pytest.raises(PackageError) as error:
        load_manifest("does-not-exist")
    assert error.value.code == "MODELS_NOT_CONNECTED"


def test_no_qdrant_client_is_added():
    pyproject = (AI_DIR / "pyproject.toml").read_text(encoding="utf-8").lower()
    assert "qdrant" not in pyproject
    for path in AI_DIR.rglob("*.py"):
        if "tests" in path.parts:
            continue
        assert "qdrant" not in path.read_text(encoding="utf-8").lower(), path
