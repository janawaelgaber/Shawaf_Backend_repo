import hashlib
import importlib
import json
import os
from collections.abc import Callable, Iterable
from functools import lru_cache
from pathlib import Path
from types import ModuleType
from typing import Any, TypeVar
from uuid import UUID

from pydantic import ValidationError

from ai.contracts.errors import PackageError
from ai.contracts.packages import (
    Detection,
    IndexResult,
    IndexStatus,
    Manifest,
    PackageMode,
    PackageModeStatus,
    SearchHit,
)


T = TypeVar("T")

MANIFEST_DIR = Path(__file__).resolve().parents[1] / "packages" / "manifests"
PACKAGE_NAMES = ("index", "search", "events")
VENDOR_DIR = Path(__file__).resolve().parents[1] / "packages" / "vendor"
# Our function name -> (the AI team's package under vendor/, its hash inventory).
VENDOR_PACKAGES = {
    "index": ("nlp", "nlp/index.artifacts.json"),
    "search": ("nlp", "nlp/search.artifacts.json"),
    "events": ("events", "events/events.artifacts.json"),
}
VENDOR_PREFIX = "ai/packages/vendor/"
WEIGHT_SUFFIXES = (".pt", ".pth", ".safetensors")


def get_mode() -> PackageMode:
    raw = os.environ.get("PACKAGE_MODE", PackageMode.UNCONNECTED.value).strip().lower()
    try:
        return PackageMode(raw)
    except ValueError:
        raise PackageError("VALIDATION_FAILED", "PACKAGE_MODE must be unconnected or real")


def load_manifest(name: str) -> Manifest:
    path = MANIFEST_DIR / f"{name}.json"
    try:
        return Manifest.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        raise PackageError("MODELS_NOT_CONNECTED", "package manifest is missing or invalid")


def _sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


@lru_cache(maxsize=8)
def _verified_inventory(vendor_dir: str, inventory: str, expected_hash: str) -> bool:
    """The manifest hash names the AI team's file inventory; the inventory names every code file.

    Weights are not hashed here: the vendor code checks each checkpoint before loading it.
    """
    root = Path(vendor_dir)
    path = root / inventory
    try:
        if _sha256(path) != expected_hash:
            return False
        files = json.loads(path.read_text(encoding="utf-8"))["files"]
        for name, digest in files.items():
            if not name.startswith(VENDOR_PREFIX) or name.endswith(WEIGHT_SUFFIXES):
                continue
            if _sha256(root / name[len(VENDOR_PREFIX):]) != digest:
                return False
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return True


def load_vendor(name: str) -> ModuleType:
    """Import the AI team's package for one call, only if it matches its manifest (SCRUM-140)."""
    manifest = load_manifest(name)
    if name not in VENDOR_PACKAGES:
        raise PackageError("MODELS_NOT_CONNECTED", "unknown model package")
    package, inventory = VENDOR_PACKAGES[name]
    if not _verified_inventory(str(VENDOR_DIR), inventory, manifest.hash):
        raise PackageError("MODELS_NOT_CONNECTED", "model package does not match its manifest")
    try:
        return importlib.import_module(f"ai.packages.vendor.{package}")
    except ImportError:
        raise PackageError("MODELS_NOT_CONNECTED", "model package is not available")


def package_mode() -> PackageModeStatus:
    mode = get_mode()
    states: dict[str, str] = {}
    for name in PACKAGE_NAMES:
        connected = False
        if mode is PackageMode.REAL:
            try:
                load_vendor(name)
                connected = True
            except PackageError:
                connected = False
        states[name] = "connected" if connected else "unconnected"
    return PackageModeStatus(mode=mode, **states)


def guarded(call: Callable[[], T]) -> T:
    try:
        return call()
    except PackageError:
        raise
    except TimeoutError:
        raise PackageError("PIPELINE_UNAVAILABLE", "model package timed out")
    except (ValidationError, ValueError, TypeError):
        raise PackageError("VALIDATION_FAILED", "model package rejected the input or returned an invalid output")
    except Exception:
        raise PackageError("PIPELINE_UNAVAILABLE", "model package failed during inference")


def check_index_result(result: Any, expected_video_id: UUID | None = None) -> IndexResult:
    try:
        checked = IndexResult.model_validate(result, from_attributes=True)
    except ValidationError:
        raise PackageError("VALIDATION_FAILED", "index result does not match the contract")
    if expected_video_id is not None and checked.video_id != expected_video_id:
        raise PackageError("VALIDATION_FAILED", "index result video_id does not match the request")
    if checked.status is IndexStatus.COMPLETED and checked.error is not None:
        raise PackageError("VALIDATION_FAILED", "completed index result must not carry an error")
    if checked.status is IndexStatus.FAILED and checked.error is None:
        raise PackageError("VALIDATION_FAILED", "failed index result must carry an error")
    return checked


def check_search_hits(
    hits: Iterable[Any],
    authorized_video_ids: Iterable[UUID],
    limit: int | None = None,
) -> list[SearchHit]:
    authorized = set(authorized_video_ids)
    kept: list[SearchHit] = []
    for raw in hits:
        try:
            hit = SearchHit.model_validate(raw, from_attributes=True)
        except ValidationError:
            continue
        if hit.video_id not in authorized:
            continue
        if hit.match_start_ms >= hit.match_end_ms:
            continue
        kept.append(hit)
    kept.sort(key=lambda hit: hit.score, reverse=True)
    if limit is not None:
        kept = kept[:limit]
    return kept


def check_detection(raw: Any, camera_id: UUID | None = None) -> Detection | None:
    """Keep a detection only if it matches the contract and, when given, names this camera."""
    try:
        detection = Detection.model_validate(raw, from_attributes=True)
    except ValidationError:
        return None
    if camera_id is not None and detection.camera_id != camera_id:
        return None
    return detection
