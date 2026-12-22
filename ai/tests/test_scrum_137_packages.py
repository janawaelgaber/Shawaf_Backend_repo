"""SCRUM-137: index_video, search and detect_events invent nothing until SCRUM-140 connects them."""

import inspect
import uuid

import pytest

from ai.contracts.errors import PackageError
from ai.contracts.packages import IndexStatus
from ai.packages.events import detect_events
from ai.packages.index import index_video
from ai.packages.search import search
from ai.pipeline.validation import get_mode

from conftest import AI_DIR

VIDEO_ID = uuid.UUID("22222222-2222-4222-8222-222222222222")
ORG_ID = uuid.UUID("11111111-1111-4111-8111-111111111111")
CAMERA_ID = uuid.UUID("55555555-5555-4555-8555-555555555555")


def vendor_that_would_answer(vendor):
    """A vendor that returns a real-looking answer, to prove unconnected mode never asks it.

    The shapes are the AI team's (SCRUM-140): index_video returns None on success, search a list
    of hits, detect_events a list of detection rows (events 2.1.0).
    """

    def index_video(*args):
        vendor.calls.append(("index_video", args))
        return None

    def search(*args):
        vendor.calls.append(("search", args))
        return [{"video_id": str(VIDEO_ID), "match_start_ms": 0, "match_end_ms": 1000, "score": 0.9}]

    def detect_events(*args):
        vendor.calls.append(("detect_events", args))
        return [{"camera_id": str(CAMERA_ID), "label": "fight", "score": 0.9, "frame_index": 1}]

    vendor.index_video = index_video
    vendor.search = search
    vendor.detect_events = detect_events
    return vendor


# ---- signatures ------------------------------------------------------------------


def test_function_signatures_match_the_ticket():
    assert list(inspect.signature(index_video).parameters) == [
        "video_path",
        "video_id",
        "organization_id",
        "camera_id",
    ]
    assert list(inspect.signature(search).parameters) == [
        "query_text",
        "authorized_video_ids",
        "identity_reference",
        "include_tentative",
        "limit",
    ]
    assert list(inspect.signature(detect_events).parameters) == ["camera_id", "frames"]


def test_package_mode_defaults_to_unconnected(monkeypatch):
    monkeypatch.delenv("PACKAGE_MODE", raising=False)
    assert get_mode().value == "unconnected"


# ---- unconnected mode --------------------------------------------------------------


def test_unconnected_index_is_failed_models_not_connected(unconnected):
    result = index_video("missing.mp4", VIDEO_ID, ORG_ID, CAMERA_ID)
    assert result.model_dump() == {
        "status": IndexStatus.FAILED,
        "error": "MODELS_NOT_CONNECTED",
        "video_id": VIDEO_ID,
    }


def test_unconnected_index_never_completes_even_with_a_vendor_present(unconnected, fake_vendor, tmp_path):
    vendor_that_would_answer(fake_vendor)
    video = tmp_path / "fixture.mp4"
    video.write_bytes(b"not really a video")

    result = index_video(str(video), VIDEO_ID, ORG_ID, CAMERA_ID)

    assert result.status is IndexStatus.FAILED
    assert result.error == "MODELS_NOT_CONNECTED"
    assert fake_vendor.calls == []


def test_unconnected_search_returns_no_hits(unconnected, fake_vendor):
    vendor_that_would_answer(fake_vendor)
    result = search("a person running", [VIDEO_ID], None, True, 10)
    assert result.model_dump() == {"hits": []}
    assert fake_vendor.calls == []


def test_unconnected_detect_events_returns_no_detections(unconnected, fake_vendor):
    vendor_that_would_answer(fake_vendor)
    result = detect_events(CAMERA_ID, [b"frame"])
    assert result.model_dump() == {"detections": []}
    assert fake_vendor.calls == []


# ---- arguments reach the package ------------------------------------------------------


@pytest.mark.parametrize("include_tentative", [True, False])
def test_search_passes_include_tentative_through_to_the_package(monkeypatch, fake_vendor, include_tentative):
    monkeypatch.setenv("PACKAGE_MODE", "real")
    vendor_that_would_answer(fake_vendor)

    search("a person running", [VIDEO_ID], None, include_tentative, 7)

    # The package compares ids as text.
    assert fake_vendor.calls == [
        ("search", ("a person running", [str(VIDEO_ID)], None, include_tentative, 7)),
    ]


def test_index_video_passes_its_four_arguments_through(monkeypatch, fake_vendor, tmp_path):
    monkeypatch.setenv("PACKAGE_MODE", "real")
    vendor_that_would_answer(fake_vendor)
    video = tmp_path / "fixture.mp4"
    video.write_bytes(b"x")

    result = index_video(str(video), VIDEO_ID, ORG_ID, CAMERA_ID)

    # The package stores ids as text.
    assert fake_vendor.calls == [
        ("index_video", (str(video), str(VIDEO_ID), str(ORG_ID), str(CAMERA_ID))),
    ]
    assert result.model_dump() == {"status": IndexStatus.COMPLETED, "error": None, "video_id": VIDEO_ID}


def test_detect_events_passes_camera_and_frames_through(monkeypatch, fake_vendor):
    monkeypatch.setenv("PACKAGE_MODE", "real")
    vendor_that_would_answer(fake_vendor)
    frames = [b"frame-1", b"frame-2"]

    detect_events(CAMERA_ID, frames)

    assert fake_vendor.calls == [("detect_events", (CAMERA_ID, frames))]


def test_real_mode_without_vendor_files_still_invents_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("PACKAGE_MODE", "real")
    monkeypatch.setattr("ai.pipeline.validation.VENDOR_DIR", tmp_path / "no-vendor")
    video = tmp_path / "fixture.mp4"
    video.write_bytes(b"x")

    result = index_video(str(video), VIDEO_ID, ORG_ID, CAMERA_ID)

    assert result.status is IndexStatus.FAILED
    assert result.error == "MODELS_NOT_CONNECTED"
    with pytest.raises(PackageError) as error:
        search("a person running", [VIDEO_ID], None, True, 5)
    assert error.value.code == "MODELS_NOT_CONNECTED"


def test_a_failing_package_call_is_a_failed_index(monkeypatch, fake_vendor, tmp_path):
    monkeypatch.setenv("PACKAGE_MODE", "real")

    def broken(*args):
        raise RuntimeError("GPU fell over")

    fake_vendor.index_video = broken
    video = tmp_path / "fixture.mp4"
    video.write_bytes(b"x")

    result = index_video(str(video), VIDEO_ID, ORG_ID, CAMERA_ID)

    assert result.status is IndexStatus.FAILED
    assert result.error == "PIPELINE_UNAVAILABLE"


# ---- SCRUM-140: the AI team's packages behind the three functions ---------------------------


def test_index_video_accepts_text_ids(monkeypatch, fake_vendor, tmp_path):
    """Regression: a str video_id used to fail the video_id check with VALIDATION_FAILED."""
    monkeypatch.setenv("PACKAGE_MODE", "real")
    vendor_that_would_answer(fake_vendor)
    video = tmp_path / "fixture.mp4"
    video.write_bytes(b"x")

    result = index_video(str(video), str(VIDEO_ID), str(ORG_ID), str(CAMERA_ID))

    assert result.model_dump() == {"status": IndexStatus.COMPLETED, "error": None, "video_id": VIDEO_ID}
    assert fake_vendor.calls == [
        ("index_video", (str(video), str(VIDEO_ID), str(ORG_ID), str(CAMERA_ID))),
    ]


@pytest.mark.parametrize("mode", ["unconnected", "real"])
def test_index_video_rejects_a_malformed_id_like_search_and_events(monkeypatch, fake_vendor, tmp_path, mode):
    monkeypatch.setenv("PACKAGE_MODE", mode)
    vendor_that_would_answer(fake_vendor)
    video = tmp_path / "fixture.mp4"
    video.write_bytes(b"x")

    with pytest.raises(ValueError):
        index_video(str(video), "not-a-uuid", ORG_ID, CAMERA_ID)
    assert fake_vendor.calls == []


def test_the_index_package_typed_error_is_the_index_error(monkeypatch, fake_vendor, tmp_path):
    from ai.packages.vendor.nlp.errors import IndexFailure

    monkeypatch.setenv("PACKAGE_MODE", "real")

    def corrupt(*args):
        raise IndexFailure("CORRUPT_FRAME")

    fake_vendor.index_video = corrupt
    video = tmp_path / "fixture.mp4"
    video.write_bytes(b"x")

    result = index_video(str(video), VIDEO_ID, ORG_ID, CAMERA_ID)

    assert result.model_dump() == {"status": IndexStatus.FAILED, "error": "CORRUPT_FRAME", "video_id": VIDEO_ID}


def test_an_embedding_space_mismatch_returns_no_hits(monkeypatch, fake_vendor):
    from ai.packages.vendor.nlp.errors import SpaceMismatch

    monkeypatch.setenv("PACKAGE_MODE", "real")

    def mismatch(*args):
        raise SpaceMismatch()

    fake_vendor.SpaceMismatch = SpaceMismatch
    fake_vendor.search = mismatch

    assert search("a person running", [VIDEO_ID], None, True, 5).model_dump() == {"hits": []}


def test_detect_events_drops_a_detection_for_another_camera(monkeypatch, fake_vendor):
    monkeypatch.setenv("PACKAGE_MODE", "real")
    other = "66666666-6666-4666-8666-666666666666"
    fake_vendor.detect_events = lambda *args: [
        {"camera_id": other, "label": "fight", "score": 0.9, "frame_index": 1},
        {"camera_id": str(CAMERA_ID), "label": "fall", "score": 0.8, "frame_index": 2},
    ]

    result = detect_events(CAMERA_ID, [b"frame"])

    assert [item.label.value for item in result.detections] == ["fall"]


ROWS = [
    {"camera_id": str(CAMERA_ID), "label": "fight", "score": 0.9, "frame_index": 1},
    {"camera_id": str(CAMERA_ID), "label": "dance", "score": 0.9, "frame_index": 2},  # dropped
]


@pytest.mark.parametrize("version, wrap", [
    ("2.0.0", lambda rows: {"detections": rows}),
    ("2.1.0", lambda rows: rows),
])
def test_detect_events_accepts_both_package_shapes_and_checks_each_row(monkeypatch, fake_vendor, version, wrap):
    monkeypatch.setenv("PACKAGE_MODE", "real")
    fake_vendor.detect_events = lambda *args: wrap(list(ROWS))

    result = detect_events(CAMERA_ID, [b"frame"]).model_dump(mode="json")

    assert result == {"detections": [ROWS[0]]}


@pytest.mark.parametrize("wrap", [lambda rows: {"detections": rows}, lambda rows: rows])
def test_detect_events_with_no_rows_is_no_detection_in_both_shapes(monkeypatch, fake_vendor, wrap):
    monkeypatch.setenv("PACKAGE_MODE", "real")
    fake_vendor.detect_events = lambda *args: wrap([])

    assert detect_events(CAMERA_ID, [b"frame"]).model_dump() == {"detections": []}


@pytest.mark.parametrize("answer", [
    None,
    "fight",
    42,
    {},
    {"hits": []},
    {"detections": None},
    {"detections": "fight"},
    {"detections": [], "error": "MODEL_FAILED"},
    ({"camera_id": str(CAMERA_ID), "label": "fight", "score": 0.9, "frame_index": 1},),
])
def test_detect_events_rejects_any_other_shape(monkeypatch, fake_vendor, answer):
    # Never read a malformed answer as "no event".
    monkeypatch.setenv("PACKAGE_MODE", "real")
    fake_vendor.detect_events = lambda *args: answer

    with pytest.raises(PackageError) as error:
        detect_events(CAMERA_ID, [b"frame"])
    assert error.value.code == "VALIDATION_FAILED"


@pytest.mark.parametrize(("name", "package"), [("index", "nlp"), ("search", "nlp"), ("events", "events")])
def test_each_manifest_hash_names_the_vendor_inventory_on_disk(name, package):
    from ai.pipeline import validation

    _, inventory = validation.VENDOR_PACKAGES[name]
    assert validation.VENDOR_PACKAGES[name][0] == package
    manifest = validation.load_manifest(name)
    assert validation._verified_inventory(str(validation.VENDOR_DIR), inventory, manifest.hash)


def test_a_vendor_file_that_differs_from_its_inventory_is_not_connected(monkeypatch, tmp_path):
    import shutil

    from ai.pipeline import validation

    copy = tmp_path / "vendor"
    shutil.copytree(validation.VENDOR_DIR / "nlp", copy / "nlp")
    (copy / "nlp" / "store.py").write_text("# changed\n", encoding="utf-8")
    monkeypatch.setattr(validation, "VENDOR_DIR", copy)

    with pytest.raises(PackageError) as error:
        validation.load_vendor("search")
    assert error.value.code == "MODELS_NOT_CONNECTED"


def test_load_vendor_imports_the_retrieval_package_for_index_and_search():
    from ai.pipeline.validation import load_vendor

    # vendor/nlp imports its model code lazily, so this needs no model dependencies.
    assert load_vendor("index").__name__ == "ai.packages.vendor.nlp"
    assert load_vendor("search") is load_vendor("index")


def test_the_tracking_bridge_leaves_a_stand_in_vendor_alone(fake_vendor):
    from ai.packages import tracks

    tracks.connect(fake_vendor)
    assert tracks._registered is False


def test_the_tracking_bridge_picks_the_nearest_tracked_frame():
    from ai.packages.tracks import _nearest

    stamps = [0, 40, 80, 120]
    assert _nearest(stamps, 41) == 1
    assert _nearest(stamps, 119) == 3
    assert _nearest(stamps, 500) is None
    assert _nearest([], 0) is None


# ---- no fake packages ----------------------------------------------------------------


def test_there_is_no_fake_package_file():
    fakes = [path for path in AI_DIR.rglob("fake_*.py") if "tests" not in path.parts]
    assert fakes == []
