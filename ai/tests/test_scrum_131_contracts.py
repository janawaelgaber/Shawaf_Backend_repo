"""SCRUM-131: vocabulary and live-label routes, the label registry, and the contract examples."""

import pytest

from ai.api.main import app
from ai.contracts.api import (
    LiveLabelsResponse,
    SearchRequest,
    SearchResponse,
    VocabularyResponse,
)
from ai.contracts.packages import (
    DetectionList,
    IndexResult,
    LiveLabel,
    PackageModeStatus,
)
from ai.registry.loader import get_label, get_live_labels, get_vocabulary, load_registry

from conftest import EXAMPLES_DIR, TEST_SECRET, call_app, load_json, signed_headers

EXPECTED_LABELS = {
    "fight": (0.70, 1000, 60),
    "fall": (0.65, 500, 60),
    "running": (0.70, 1000, 30),
    "crowd_formation": (0.60, 3000, 120),
    "fire": (0.60, 1000, 300),
}

ROUTES = ["/internal/v1/vocabulary", "/internal/v1/live-events/labels"]


# ---- registry ----------------------------------------------------------------


def test_registry_has_exactly_the_five_labels():
    names = [label.name for label in load_registry().labels]
    assert len(names) == 5
    assert set(names) == set(EXPECTED_LABELS) == {label.value for label in LiveLabel}


@pytest.mark.parametrize("name", sorted(EXPECTED_LABELS))
def test_registry_defaults_match_the_tickets(name):
    label = get_label(name)
    assert (label.min_score, label.min_duration_ms, label.cooldown_s) == EXPECTED_LABELS[name]


def test_crowd_formation_is_060_3000_120_with_no_people_count():
    crowd = get_label("crowd_formation").model_dump()
    assert crowd == {"name": "crowd_formation", "min_score": 0.60, "min_duration_ms": 3000, "cooldown_s": 120}


def test_registry_matches_the_contract_examples():
    assert get_live_labels().model_dump() == load_json(EXAMPLES_DIR / "live_event_labels.json")
    assert get_vocabulary().model_dump() == load_json(EXAMPLES_DIR / "vocabulary.json")


# ---- routes --------------------------------------------------------------------


def test_vocabulary_route_returns_the_labels_when_signed(hmac_secret):
    path = "/internal/v1/vocabulary"
    status, body = call_app(app, "GET", path, headers=signed_headers("GET", path))
    assert status == 200
    assert body == load_json(EXAMPLES_DIR / "vocabulary.json")


def test_live_labels_route_returns_the_five_labels_when_signed(hmac_secret):
    path = "/internal/v1/live-events/labels"
    status, body = call_app(app, "GET", path, headers=signed_headers("GET", path))
    assert status == 200
    assert body == load_json(EXAMPLES_DIR / "live_event_labels.json")
    LiveLabelsResponse.model_validate(body)


@pytest.mark.parametrize("path", ROUTES)
def test_route_rejects_a_request_with_no_signature_headers_with_401(hmac_secret, path):
    status, body = call_app(app, "GET", path)
    assert status == 401
    assert body["detail"]["code"] == "INVALID_SIGNATURE"


@pytest.mark.parametrize("path", ROUTES)
@pytest.mark.parametrize(
    "missing", ["X-Shawaf-Service", "X-Shawaf-Timestamp", "X-Shawaf-Signature", "X-Request-Id"]
)
def test_route_rejects_a_request_missing_one_header_with_401(hmac_secret, path, missing):
    headers = signed_headers("GET", path)
    del headers[missing]
    status, body = call_app(app, "GET", path, headers=headers)
    assert status == 401
    assert body["detail"]["code"] == "INVALID_SIGNATURE"


@pytest.mark.parametrize("path", ROUTES)
def test_route_rejects_a_wrong_signature_with_401(hmac_secret, path):
    headers = signed_headers("GET", path, secret="not-the-secret")
    status, body = call_app(app, "GET", path, headers=headers)
    assert status == 401
    assert body["detail"]["code"] == "INVALID_SIGNATURE"


@pytest.mark.parametrize("path", ROUTES)
def test_route_rejects_a_stale_timestamp_with_401(hmac_secret, path):
    import time

    headers = signed_headers("GET", path, timestamp=str(int(time.time()) - 301))
    status, body = call_app(app, "GET", path, headers=headers)
    assert status == 401
    assert body["detail"]["code"] == "INVALID_SIGNATURE"


@pytest.mark.parametrize("path", ROUTES)
def test_route_rejects_the_wrong_service_with_401(hmac_secret, path):
    headers = signed_headers("GET", path, service="inference")
    status, body = call_app(app, "GET", path, headers=headers)
    assert status == 401


@pytest.mark.parametrize("path", ROUTES)
def test_route_rejects_every_request_when_the_secret_is_not_set(monkeypatch, path):
    monkeypatch.delenv("NEST_TO_AI_HMAC_SECRET", raising=False)
    status, _ = call_app(app, "GET", path, headers=signed_headers("GET", path, secret=TEST_SECRET))
    assert status == 401


# ---- contract examples ------------------------------------------------------------

EXAMPLE_MODELS = {
    "detection_list.json": DetectionList,
    "index_result_completed.json": IndexResult,
    "index_result_failed.json": IndexResult,
    "live_event_labels.json": LiveLabelsResponse,
    "package_mode.json": PackageModeStatus,
    "search_request.json": SearchRequest,
    "search_response.json": SearchResponse,
    "vocabulary.json": VocabularyResponse,
}


def test_every_example_file_has_a_model():
    assert sorted(path.name for path in EXAMPLES_DIR.glob("*.json")) == sorted(EXAMPLE_MODELS)


@pytest.mark.parametrize("filename", sorted(EXAMPLE_MODELS))
def test_example_validates_against_its_model(filename):
    raw = load_json(EXAMPLES_DIR / filename)
    model = EXAMPLE_MODELS[filename].model_validate(raw)
    assert model.model_dump(mode="json") == raw


def test_search_request_example_is_phase_1():
    request = SearchRequest.model_validate(load_json(EXAMPLES_DIR / "search_request.json"))
    assert request.include_tentative is True
    assert request.identity_reference is None


def test_search_request_rejects_include_tentative_false_like_the_schema():
    from pydantic import ValidationError

    raw = load_json(EXAMPLES_DIR / "search_request.json")
    with pytest.raises(ValidationError):
        SearchRequest.model_validate({**raw, "include_tentative": False})


def test_search_hit_example_has_exactly_the_four_fields():
    hit = load_json(EXAMPLES_DIR / "search_response.json")["data"]["hits"][0]
    assert set(hit) == {"video_id", "match_start_ms", "match_end_ms", "score"}


def test_detection_example_has_exactly_the_four_fields():
    detection = load_json(EXAMPLES_DIR / "detection_list.json")["detections"][0]
    assert set(detection) == {"camera_id", "label", "score", "frame_index"}
