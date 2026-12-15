"""SCRUM-137: index_video, search and detect_events invent nothing until SCRUM-140 connects them."""

import inspect
import uuid

import pytest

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
    """A vendor that returns a real-looking answer, to prove unconnected mode never asks it."""

    def index_video(*args):
        vendor.calls.append(("index_video", args))
        return {"status": "completed", "error": None, "video_id": str(VIDEO_ID)}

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

    assert fake_vendor.calls == [
        ("search", ("a person running", [VIDEO_ID], None, include_tentative, 7)),
    ]


def test_index_video_passes_its_four_arguments_through(monkeypatch, fake_vendor, tmp_path):
    monkeypatch.setenv("PACKAGE_MODE", "real")
    vendor_that_would_answer(fake_vendor)
    video = tmp_path / "fixture.mp4"
    video.write_bytes(b"x")

    result = index_video(str(video), VIDEO_ID, ORG_ID, CAMERA_ID)

    assert fake_vendor.calls == [("index_video", (str(video), VIDEO_ID, ORG_ID, CAMERA_ID))]
    assert result.status is IndexStatus.COMPLETED


def test_detect_events_passes_camera_and_frames_through(monkeypatch, fake_vendor):
    monkeypatch.setenv("PACKAGE_MODE", "real")
    vendor_that_would_answer(fake_vendor)
    frames = [b"frame-1", b"frame-2"]

    detect_events(CAMERA_ID, frames)

    assert fake_vendor.calls == [("detect_events", (CAMERA_ID, frames))]


def test_real_mode_without_vendor_files_still_invents_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("PACKAGE_MODE", "real")
    video = tmp_path / "fixture.mp4"
    video.write_bytes(b"x")

    result = index_video(str(video), VIDEO_ID, ORG_ID, CAMERA_ID)

    assert result.status is IndexStatus.FAILED
    assert result.error == "MODELS_NOT_CONNECTED"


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


# ---- no fake packages ----------------------------------------------------------------


def test_there_is_no_fake_package_file():
    fakes = [path for path in AI_DIR.rglob("fake_*.py") if "tests" not in path.parts]
    assert fakes == []
