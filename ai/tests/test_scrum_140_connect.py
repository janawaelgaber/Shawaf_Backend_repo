"""SCRUM-140: the detection/tracking hash gate and package_mode().

No weights are needed: the gate is tested on a small copy, and the real inventory is compared with
the files that are present (weights are git-ignored and absent in CI) and with weights.lock.json.
"""

import json
import types
import uuid

import pytest

from ai.contracts.errors import PackageError
from ai.contracts.packages import IndexStatus, PackageModeStatus
from ai.packages import tracks
from ai.packages.index import index_video
from ai.pipeline import validation
from ai.packages.tools import make_tracks_inventory

from conftest import AI_DIR, EXAMPLES_DIR, load_json

VENDOR = AI_DIR / "packages" / "vendor"
PREFIX = "ai/packages/vendor/"
WEIGHT_SUFFIXES = (".pt", ".pth", ".safetensors")
INVENTORY = load_json(AI_DIR / "packages" / "tracks.artifacts.json")["files"]
LOCK = load_json(AI_DIR / "packages" / "tools" / "weights.lock.json")

VIDEO_ID = uuid.UUID("22222222-2222-4222-8222-222222222222")
ORG_ID = uuid.UUID("11111111-1111-4111-8111-111111111111")
CAMERA_ID = uuid.UUID("55555555-5555-4555-8555-555555555555")


# ---- the real inventory ------------------------------------------------------------


def test_the_inventory_lists_every_detection_and_tracking_file_on_disk():
    on_disk = {
        PREFIX + path.relative_to(VENDOR).as_posix()
        for group in ("detection", "tracking")
        for path in (VENDOR / group).rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"
    }
    assert on_disk <= set(INVENTORY)
    # Only weights may be absent (they are downloaded, not committed).
    assert all(name.endswith(WEIGHT_SUFFIXES) for name in set(INVENTORY) - on_disk)


def test_every_listed_code_file_matches_its_hash():
    for name, digest in INVENTORY.items():
        if name.endswith(WEIGHT_SUFFIXES):
            continue
        assert tracks._sha256(VENDOR / name[len(PREFIX):]) == digest, name


def test_the_inventory_weights_are_the_weights_lock_entries():
    locked = {item["path"]: item["sha256"] for item in LOCK["files"] if item["group"] in ("detection", "tracking")}
    listed = {name: digest for name, digest in INVENTORY.items() if name.endswith(WEIGHT_SUFFIXES)}
    assert listed == locked
    assert set(tracks.REQUIRED) == set(listed)


def test_the_real_files_pass_when_the_weights_are_installed():
    if not (tracks.DETECTOR_WEIGHTS.is_file() and tracks.REID_WEIGHTS.is_file()):
        pytest.skip("detection/tracking weights are not installed")
    tracks.verify_artifacts()


# ---- ai/packages/tools/make_tracks_inventory.py -----------------------------------------------


def test_the_tool_lists_the_same_code_files_as_the_inventory():
    found = make_tracks_inventory.build()
    listed_code = {n: d for n, d in INVENTORY.items() if not n.endswith(WEIGHT_SUFFIXES)}
    found_code = {n: d for n, d in found.items() if not n.endswith(WEIGHT_SUFFIXES)}
    assert found_code == listed_code


def test_the_tool_check_passes_on_this_repository_when_the_weights_are_installed(capsys):
    if not (tracks.DETECTOR_WEIGHTS.is_file() and tracks.REID_WEIGHTS.is_file()):
        pytest.skip("detection/tracking weights are not installed")
    assert make_tracks_inventory.main(["--check"]) == 0
    # And the committed file is exactly what the tool writes.
    expected = make_tracks_inventory.render(make_tracks_inventory.build())
    assert (AI_DIR / "packages" / "tracks.artifacts.json").read_bytes() == expected.encode()


@pytest.fixture
def tool_copy(tmp_path):
    """A small vendor folder, a lock for its two weights, and an inventory path."""
    vendor = tmp_path / "vendor"
    files = {
        "detection/shawaf_detection/__init__.py": b"VERSION = 1\n",
        "detection/shawaf_detection/__pycache__/x.cpython-312.pyc": b"cache",
        "detection/best.pt": b"detector weights",
        "tracking/reid/03_backbones_R0__OSNet_R0__seed2__model_best.pth": b"reid weights",
    }
    for rel, data in files.items():
        (vendor / rel).parent.mkdir(parents=True, exist_ok=True)
        (vendor / rel).write_bytes(data)
    lock = tmp_path / "weights.lock.json"
    lock.write_text(json.dumps({"files": [
        {"group": "detection", "path": PREFIX + "detection/best.pt",
         "sha256": make_tracks_inventory.sha256(vendor / "detection/best.pt")},
        {"group": "tracking", "path": PREFIX + "tracking/reid/03_backbones_R0__OSNet_R0__seed2__model_best.pth",
         "sha256": make_tracks_inventory.sha256(vendor / "tracking/reid/03_backbones_R0__OSNet_R0__seed2__model_best.pth")},
    ]}), encoding="utf-8")
    inventory = tmp_path / "tracks.artifacts.json"

    def run(*argv):
        return make_tracks_inventory.main(list(argv), vendor=vendor, inventory=inventory, lock=lock)

    return types.SimpleNamespace(vendor=vendor, lock=lock, inventory=inventory, run=run)


def test_the_tool_writes_a_list_the_gate_accepts_and_check_passes(tool_copy, monkeypatch):
    monkeypatch.setattr(tracks, "_verified", set())
    assert tool_copy.run() == 0
    listed = json.loads(tool_copy.inventory.read_text(encoding="utf-8"))["files"]
    assert not any("__pycache__" in name for name in listed)
    assert tool_copy.run("--check") == 0
    tracks.verify_artifacts(tool_copy.vendor, tool_copy.inventory)


@pytest.mark.parametrize("change", ["edit", "add", "remove"])
def test_the_tool_check_fails_when_a_file_changes(tool_copy, change):
    assert tool_copy.run() == 0
    code = tool_copy.vendor / "detection/shawaf_detection/__init__.py"
    if change == "edit":
        code.write_bytes(b"VERSION = 2\n")
    elif change == "add":
        (code.parent / "new.py").write_bytes(b"")
    else:
        code.unlink()
    before = tool_copy.inventory.read_bytes()
    assert tool_copy.run("--check") == 1
    assert tool_copy.inventory.read_bytes() == before  # --check changes nothing


@pytest.mark.parametrize("problem", ["missing", "different"])
def test_the_tool_refuses_to_write_when_a_weight_is_missing_or_not_the_locked_one(tool_copy, problem):
    weight = tool_copy.vendor / "detection/best.pt"
    if problem == "missing":
        weight.unlink()
    else:
        weight.write_bytes(b"other weights")
    assert tool_copy.run() == 1
    assert not tool_copy.inventory.exists()


def test_the_tool_check_fails_without_an_inventory(tool_copy):
    assert tool_copy.run("--check") == 1


# ---- the gate on a small copy -------------------------------------------------------


@pytest.fixture
def small_vendor(tmp_path, monkeypatch):
    """A vendor folder with one code file and the two weights, and its inventory."""
    root = tmp_path / "vendor"
    files = {
        "detection/shawaf_detection/__init__.py": b"VERSION = 1\n",
        "detection/best.pt": b"detector weights",
        "tracking/reid/03_backbones_R0__OSNet_R0__seed2__model_best.pth": b"reid weights",
    }
    for rel, data in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    inventory = tmp_path / "tracks.artifacts.json"

    def write(listing=None):
        listing = listing if listing is not None else {PREFIX + rel: tracks._sha256(root / rel) for rel in files}
        inventory.write_text(json.dumps({"files": listing}), encoding="utf-8")
        return listing

    write()
    monkeypatch.setattr(tracks, "_verified", set())
    return types.SimpleNamespace(root=root, inventory=inventory, write=write)


def assert_pipeline_unavailable(small_vendor):
    with pytest.raises(PackageError) as caught:
        tracks.verify_artifacts(small_vendor.root, small_vendor.inventory)
    assert caught.value.code == "PIPELINE_UNAVAILABLE"
    assert caught.value.http_status == 503


def test_matching_files_pass(small_vendor):
    tracks.verify_artifacts(small_vendor.root, small_vendor.inventory)


def test_a_changed_code_file_is_pipeline_unavailable(small_vendor):
    (small_vendor.root / "detection/shawaf_detection/__init__.py").write_bytes(b"VERSION = 2\n")
    assert_pipeline_unavailable(small_vendor)


@pytest.mark.parametrize("weight", ["detection/best.pt", "tracking/reid/03_backbones_R0__OSNet_R0__seed2__model_best.pth"])
def test_a_changed_weight_is_pipeline_unavailable(small_vendor, weight):
    (small_vendor.root / weight).write_bytes(b"other weights")
    assert_pipeline_unavailable(small_vendor)


def test_a_missing_file_is_pipeline_unavailable(small_vendor):
    (small_vendor.root / "detection/best.pt").unlink()
    assert_pipeline_unavailable(small_vendor)


def test_an_inventory_without_a_weight_is_pipeline_unavailable(small_vendor):
    listing = small_vendor.write()
    del listing[PREFIX + "detection/best.pt"]
    small_vendor.write(listing)
    assert_pipeline_unavailable(small_vendor)


@pytest.mark.parametrize("name", ["ai/packages/other/x.py", PREFIX + "../outside.py"])
def test_a_path_outside_the_vendor_folder_is_pipeline_unavailable(small_vendor, name):
    (small_vendor.root.parent / "outside.py").write_bytes(b"x")
    listing = small_vendor.write()
    listing[name] = tracks._sha256(small_vendor.root.parent / "outside.py")
    small_vendor.write(listing)
    assert_pipeline_unavailable(small_vendor)


@pytest.mark.parametrize("text", ["", "not json", "[]", '{"files": []}', '{"other": {}}'])
def test_an_unreadable_inventory_is_pipeline_unavailable(small_vendor, text):
    small_vendor.inventory.write_text(text, encoding="utf-8")
    assert_pipeline_unavailable(small_vendor)


def test_a_missing_inventory_is_pipeline_unavailable(small_vendor):
    small_vendor.inventory.unlink()
    assert_pipeline_unavailable(small_vendor)


def test_a_failed_check_is_not_cached(small_vendor):
    target = small_vendor.root / "detection/best.pt"
    target.write_bytes(b"other weights")
    assert_pipeline_unavailable(small_vendor)
    target.write_bytes(b"detector weights")
    tracks.verify_artifacts(small_vendor.root, small_vendor.inventory)


# ---- the gate on the index call -----------------------------------------------------


@pytest.fixture
def real_index_stand_in(small_vendor, monkeypatch, tmp_path):
    """index_video in real mode, with a module named like the real NLP package behind load_vendor."""
    nlp = types.ModuleType("ai.packages.vendor.nlp")
    nlp.calls = []
    nlp.index_video = lambda *args: nlp.calls.append(args)
    monkeypatch.setenv("PACKAGE_MODE", "real")
    monkeypatch.setattr("ai.packages.index.load_vendor", lambda name: nlp)
    monkeypatch.setattr(tracks, "VENDOR_DIR", small_vendor.root)
    monkeypatch.setattr(tracks, "INVENTORY", small_vendor.inventory)
    # Registration itself imports the real NLP package; it is not what these tests check.
    monkeypatch.setattr(tracks, "_registered", True)
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"not read by the stand-in")
    return types.SimpleNamespace(nlp=nlp, clip=clip, vendor=small_vendor)


def test_index_video_fails_with_pipeline_unavailable_and_never_runs_the_package(real_index_stand_in):
    (real_index_stand_in.vendor.root / "detection/best.pt").write_bytes(b"tampered")

    result = index_video(str(real_index_stand_in.clip), VIDEO_ID, ORG_ID, CAMERA_ID)

    assert result.model_dump(mode="json") == {
        "status": "failed", "error": "PIPELINE_UNAVAILABLE", "video_id": str(VIDEO_ID),
    }
    assert real_index_stand_in.nlp.calls == []


def test_index_video_runs_the_package_when_the_files_match(real_index_stand_in):
    result = index_video(str(real_index_stand_in.clip), VIDEO_ID, ORG_ID, CAMERA_ID)

    assert result.status is IndexStatus.COMPLETED
    assert len(real_index_stand_in.nlp.calls) == 1


def test_a_stand_in_vendor_is_not_gated(small_vendor, monkeypatch):
    # Only the real NLP module is bridged (and gated); test stand-ins are left alone.
    monkeypatch.setattr(tracks, "INVENTORY", small_vendor.inventory)
    small_vendor.inventory.unlink()
    tracks.connect(types.SimpleNamespace())


# ---- package_mode() ------------------------------------------------------------------


def test_package_mode_unconnected_reports_every_package_unconnected_and_loads_nothing(monkeypatch):
    monkeypatch.setenv("PACKAGE_MODE", "unconnected")
    monkeypatch.setattr(validation, "load_vendor", lambda name: pytest.fail("load_vendor was called"))

    assert validation.package_mode().model_dump(mode="json") == {
        "mode": "unconnected", "index": "unconnected", "search": "unconnected", "events": "unconnected",
    }


def test_package_mode_real_with_every_package_loaded_is_the_contract_example(monkeypatch):
    monkeypatch.setenv("PACKAGE_MODE", "real")
    loaded = []
    monkeypatch.setattr(validation, "load_vendor", loaded.append)

    status = validation.package_mode()

    assert status.model_dump(mode="json") == load_json(EXAMPLES_DIR / "package_mode.json")
    assert loaded == ["index", "search", "events"]


@pytest.mark.parametrize("failing", ["index", "search", "events"])
def test_package_mode_real_marks_a_package_that_does_not_load_unconnected(monkeypatch, failing):
    monkeypatch.setenv("PACKAGE_MODE", "real")

    def load_vendor(name):
        if name == failing:
            raise PackageError("MODELS_NOT_CONNECTED", "model package does not match its manifest")

    monkeypatch.setattr(validation, "load_vendor", load_vendor)

    status = validation.package_mode().model_dump(mode="json")

    assert status["mode"] == "real"
    assert {name: status[name] for name in ("index", "search", "events")} == {
        name: "unconnected" if name == failing else "connected" for name in ("index", "search", "events")
    }


def test_package_mode_rejects_an_unknown_mode(monkeypatch):
    monkeypatch.setenv("PACKAGE_MODE", "fake")
    with pytest.raises(PackageError) as caught:
        validation.package_mode()
    assert caught.value.code == "VALIDATION_FAILED"


def test_package_mode_has_exactly_the_contract_fields():
    assert set(PackageModeStatus.model_fields) == {"mode", "index", "search", "events"}
