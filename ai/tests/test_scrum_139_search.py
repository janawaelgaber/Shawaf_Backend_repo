"""SCRUM-139: checkers, POST /internal/v1/search, and the analytics.search_calls insert."""

import json
import uuid

import pytest
from sqlalchemy.dialects import postgresql

from ai.api.main import app
from ai.contracts.errors import PackageError
from ai.contracts.packages import IndexStatus
from ai.packages.events import detect_events
from ai.pipeline.validation import check_detection, check_index_result, check_search_hits

from conftest import SEARCH_FIXTURES_DIR, call_app, load_json, signed_headers

PATH = "/internal/v1/search"
HIT_FIELDS = {"video_id", "match_start_ms", "match_end_ms", "score"}
SEARCH_CALL_COLUMNS = {
    "search_id",
    "organization_id",
    "include_tentative",
    "request_limit",
    "hit_count",
    "called_at",
}

AUTHORIZED = load_json(SEARCH_FIXTURES_DIR / "authorized_video_ids.json")
HITS_RAW = load_json(SEARCH_FIXTURES_DIR / "hits_raw.json")
HITS_EXPECTED = load_json(SEARCH_FIXTURES_DIR / "hits_expected.json")
UNAUTHORIZED_VIDEO = "44444444-4444-4444-8444-444444444444"
CAMERA_ID = "55555555-5555-4555-8555-555555555555"


class FakeDatabase:
    """Stands in for analytics.search_calls behind new_session().

    Each insert is compiled for PostgreSQL, so the test sees the real columns
    and the real ON CONFLICT clause the repository sends.
    """

    def __init__(self, fail_with: Exception | None = None):
        self.rows: dict[str, dict] = {}
        self.statements: list[str] = []
        self.commits = 0
        self.fail_with = fail_with

    def session(self):
        return FakeSession(self)


class FakeSession:
    def __init__(self, db: FakeDatabase):
        self.db = db

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, statement):
        if self.db.fail_with is not None:
            raise self.db.fail_with
        compiled = statement.compile(dialect=postgresql.dialect())
        sql = str(compiled)
        self.db.statements.append(sql)
        params = dict(compiled.params)
        if "ON CONFLICT (search_id) DO NOTHING" in sql and str(params["search_id"]) in self.db.rows:
            return
        self.db.rows[str(params["search_id"])] = params

    def commit(self):
        self.db.commits += 1


@pytest.fixture
def db(monkeypatch):
    database = FakeDatabase()
    monkeypatch.setattr("ai.api.routes.search.new_session", database.session)
    return database


@pytest.fixture
def vendor_hits(monkeypatch, fake_vendor):
    """Real mode with a stand-in search package. Set `vendor_hits.hits` to change the answer."""
    monkeypatch.setenv("PACKAGE_MODE", "real")
    fake_vendor.hits = HITS_RAW

    def search(*args):
        fake_vendor.calls.append(("search", args))
        return fake_vendor.hits

    fake_vendor.search = search
    return fake_vendor


def request_body(**overrides) -> bytes:
    body = {
        "search_id": "66666666-6666-4666-8666-666666666666",
        "organization_id": "11111111-1111-4111-8111-111111111111",
        "query_text": "a person in a red shirt running",
        "authorized_video_ids": AUTHORIZED,
        "identity_reference": None,
        "include_tentative": True,
        "limit": 10,
    }
    body.update(overrides)
    return json.dumps(body).encode()


def post_search(body: bytes, headers: dict | None = None):
    return call_app(app, "POST", PATH, body=body, headers=headers or signed_headers("POST", PATH, body))


# ---- checkers --------------------------------------------------------------------


def test_fixture_hits_are_checked_to_the_expected_list():
    checked = check_search_hits(HITS_RAW, [uuid.UUID(v) for v in AUTHORIZED])
    assert [hit.model_dump(mode="json") for hit in checked] == HITS_EXPECTED


def test_a_hit_for_an_unauthorized_video_is_absent():
    checked = check_search_hits(HITS_RAW, [uuid.UUID(v) for v in AUTHORIZED])
    assert UNAUTHORIZED_VIDEO not in {str(hit.video_id) for hit in checked}


@pytest.mark.parametrize(
    "start, end",
    [(9000, 9000), (5000, 1000), (-1, 1000)],
    ids=["empty range", "reversed range", "negative start"],
)
def test_a_bad_time_range_is_absent(start, end):
    hit = {"video_id": AUTHORIZED[0], "match_start_ms": start, "match_end_ms": end, "score": 0.9}
    assert check_search_hits([hit], [uuid.UUID(AUTHORIZED[0])]) == []


def test_a_hit_with_no_start_is_absent():
    hit = {"video_id": AUTHORIZED[0], "match_end_ms": 1000, "score": 0.9}
    assert check_search_hits([hit], [uuid.UUID(AUTHORIZED[0])]) == []


def test_a_valid_hit_keeps_its_four_fields():
    hit = HITS_EXPECTED[0]
    [checked] = check_search_hits([hit], [uuid.UUID(hit["video_id"])])
    assert checked.model_dump(mode="json") == hit


def test_checked_hits_respect_the_limit():
    checked = check_search_hits(HITS_RAW, [uuid.UUID(v) for v in AUTHORIZED], limit=1)
    assert [hit.model_dump(mode="json") for hit in checked] == HITS_EXPECTED[:1]


@pytest.mark.parametrize("label", ["dance", "person", "Fight", ""])
def test_an_unknown_live_label_is_absent(label):
    detection = {"camera_id": CAMERA_ID, "label": label, "score": 0.9, "frame_index": 1}
    assert check_detection(detection) is None


@pytest.mark.parametrize("score", [-0.01, 1.01])
def test_a_detection_score_outside_0_to_1_is_absent(score):
    detection = {"camera_id": CAMERA_ID, "label": "fight", "score": score, "frame_index": 1}
    assert check_detection(detection) is None


@pytest.mark.parametrize("label", ["fight", "fall", "running", "crowd_formation", "fire"])
def test_each_of_the_five_labels_is_kept(label):
    detection = {"camera_id": CAMERA_ID, "label": label, "score": 0.9, "frame_index": 1}
    assert check_detection(detection).model_dump(mode="json") == detection


def test_a_detection_with_valid_boxes_is_kept_with_its_boxes():
    # 09 §6: boxes are optional, normalized 0..1, in the AI team's [x1, y1, x2, y2] form.
    detection = {
        "camera_id": CAMERA_ID, "label": "fight", "score": 0.9, "frame_index": 1,
        "boxes": [[0.1, 0.2, 0.5, 0.9], [0.0, 0.0, 1.0, 1.0]],
    }
    assert check_detection(detection).model_dump(mode="json") == detection


def test_a_detection_with_no_boxes_or_empty_boxes_keeps_the_four_fields():
    four = {"camera_id": CAMERA_ID, "label": "fall", "score": 0.7, "frame_index": 2}
    for raw in (four, {**four, "boxes": []}):
        assert check_detection(raw).model_dump(mode="json") == four


@pytest.mark.parametrize(
    "boxes",
    [
        [[0.5, 0.2, 0.1, 0.9]],  # x1 >= x2
        [[0.1, 0.9, 0.5, 0.2]],  # y1 >= y2
        [[0.0, 0.0, 1.2, 1.0]],  # not normalized
        [[-0.1, 0.0, 0.5, 0.5]],
        [[0.0, 0.0, float("nan"), 1.0]],
        [[0.0, 0.0, 1.0]],  # three numbers
        [{"x1": 0.0, "y1": 0.0, "x2": 1.0, "y2": 1.0}],
        "box",
    ],
)
def test_a_detection_with_an_invalid_box_is_absent(boxes):
    detection = {"camera_id": CAMERA_ID, "label": "fire", "score": 0.9, "frame_index": 1, "boxes": boxes}
    assert check_detection(detection) is None


def test_detect_events_keeps_a_package_row_that_carries_boxes(monkeypatch, fake_vendor):
    monkeypatch.setenv("PACKAGE_MODE", "real")
    row = {"camera_id": CAMERA_ID, "label": "fire", "score": 0.8, "frame_index": 3, "boxes": [[0.2, 0.2, 0.6, 0.7]]}
    fake_vendor.detect_events = lambda *args: {"detections": [row]}

    result = detect_events(uuid.UUID(CAMERA_ID), [b"frame"])

    assert result.model_dump(mode="json") == {"detections": [row]}


def test_detect_events_drops_bad_detections_from_the_package(monkeypatch, fake_vendor):
    monkeypatch.setenv("PACKAGE_MODE", "real")
    good = {"camera_id": CAMERA_ID, "label": "fall", "score": 0.8, "frame_index": 3}
    # Events 2.1.0 returns a list of rows; the wrapper builds the envelope.
    fake_vendor.detect_events = lambda *args: [
        good,
        {"camera_id": CAMERA_ID, "label": "dance", "score": 0.9, "frame_index": 4},
        {"camera_id": CAMERA_ID, "label": "fire", "score": 1.5, "frame_index": 5},
    ]

    result = detect_events(uuid.UUID(CAMERA_ID), [b"frame"])

    assert result.model_dump(mode="json") == {"detections": [good]}


def test_models_not_connected_stays_a_failed_index():
    video_id = uuid.UUID(AUTHORIZED[0])
    raw = {"status": "failed", "error": "MODELS_NOT_CONNECTED", "video_id": str(video_id)}
    checked = check_index_result(raw, video_id)
    assert checked.status is IndexStatus.FAILED
    assert checked.error == "MODELS_NOT_CONNECTED"


@pytest.mark.parametrize(
    "raw",
    [
        {"status": "completed", "error": None},
        {"status": "done", "error": None, "video_id": "22222222-2222-4222-8222-222222222222"},
        {"status": "completed", "error": None, "video_id": "33333333-3333-4333-8333-333333333333"},
    ],
    ids=["no video_id", "unknown status", "other video_id"],
)
def test_a_bad_index_result_is_rejected(raw):
    with pytest.raises(PackageError) as error:
        check_index_result(raw, uuid.UUID("22222222-2222-4222-8222-222222222222"))
    assert error.value.code == "VALIDATION_FAILED"


# ---- POST /internal/v1/search ----------------------------------------------------------


def test_route_returns_only_checked_hits(hmac_secret, db, vendor_hits):
    status, body = post_search(request_body())
    assert status == 200
    assert body == {"data": {"hits": HITS_EXPECTED}}


def test_route_hits_have_four_fields_and_no_playback_times(hmac_secret, db, vendor_hits):
    _, body = post_search(request_body())
    for hit in body["data"]["hits"]:
        assert set(hit) == HIT_FIELDS
        assert "playback_start_ms" not in hit
        assert "playback_end_ms" not in hit


def test_route_never_returns_an_unauthorized_video(hmac_secret, db, vendor_hits):
    _, body = post_search(request_body())
    assert UNAUTHORIZED_VIDEO not in {hit["video_id"] for hit in body["data"]["hits"]}


def test_route_passes_include_tentative_true_to_the_package(hmac_secret, db, vendor_hits):
    post_search(request_body())
    [(_, args)] = vendor_hits.calls
    assert args[3] is True


def test_route_in_unconnected_mode_returns_no_hits_and_records_zero(hmac_secret, db, unconnected):
    status, body = post_search(request_body())
    assert status == 200
    assert body == {"data": {"hits": []}}
    [row] = db.rows.values()
    assert row["hit_count"] == 0


def test_one_search_inserts_one_row_with_hit_count_equal_to_the_hits(hmac_secret, db, vendor_hits):
    _, body = post_search(request_body())

    assert len(db.rows) == 1
    [row] = db.rows.values()
    assert row["hit_count"] == len(body["data"]["hits"]) == 2
    assert str(row["search_id"]) == "66666666-6666-4666-8666-666666666666"
    assert str(row["organization_id"]) == "11111111-1111-4111-8111-111111111111"
    assert row["include_tentative"] is True
    assert row["request_limit"] == 10
    assert row["called_at"] is not None
    assert db.commits == 1


def test_the_row_has_only_the_six_columns_and_no_query_or_hits(hmac_secret, db, vendor_hits):
    post_search(request_body())

    [row] = db.rows.values()
    assert set(row) == SEARCH_CALL_COLUMNS
    [sql] = db.statements
    for forbidden in ("query_text", "authorized_video_ids", "identity_reference", "score", "hits"):
        assert forbidden not in sql


def test_a_repeated_search_id_keeps_the_first_row_and_this_calls_hits(hmac_secret, db, vendor_hits):
    first_status, first = post_search(request_body())
    first_row = dict(db.rows["66666666-6666-4666-8666-666666666666"])

    vendor_hits.hits = HITS_EXPECTED[1:]
    second_status, second = post_search(request_body())

    assert first_status == second_status == 200
    assert first == {"data": {"hits": HITS_EXPECTED}}
    assert second == {"data": {"hits": HITS_EXPECTED[1:]}}
    assert db.rows == {"66666666-6666-4666-8666-666666666666": first_row}
    assert all("ON CONFLICT (search_id) DO NOTHING" in sql for sql in db.statements)


def test_a_bad_hmac_returns_401_and_writes_nothing(hmac_secret, db, vendor_hits):
    body = request_body()
    status, response = post_search(body, headers=signed_headers("POST", PATH, body, secret="wrong"))
    assert status == 401
    assert response["detail"]["code"] == "INVALID_SIGNATURE"
    assert db.rows == {}
    assert vendor_hits.calls == []


def test_an_unsigned_search_returns_401_and_writes_nothing(hmac_secret, db, vendor_hits):
    status, response = call_app(app, "POST", PATH, body=request_body())
    assert status == 401
    assert response["detail"]["code"] == "INVALID_SIGNATURE"
    assert db.rows == {}
    assert vendor_hits.calls == []


def test_include_tentative_false_is_rejected_before_the_package_runs(hmac_secret, db, vendor_hits):
    status, _ = post_search(request_body(include_tentative=False))
    assert status == 422
    assert db.rows == {}
    assert vendor_hits.calls == []


def test_a_body_changed_after_signing_returns_401(hmac_secret, db, vendor_hits):
    headers = signed_headers("POST", PATH, request_body())
    status, _ = post_search(request_body(limit=5), headers=headers)
    assert status == 401
    assert db.rows == {}


def test_a_failed_insert_returns_500(hmac_secret, monkeypatch, vendor_hits):
    database = FakeDatabase(fail_with=RuntimeError("analytics is down"))
    monkeypatch.setattr("ai.api.routes.search.new_session", database.session)

    status, body = post_search(request_body())

    assert status == 500
    assert "hits" not in str(body)


# ---- against a real Postgres (TEST_DATABASE_URL) ------------------------------------------


@pytest.mark.db
def test_record_search_call_keeps_the_first_row_in_postgres(migrated_db):
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session

    from ai.persistence.repositories import record_search_call

    engine = create_engine(migrated_db.ai)
    search_id = uuid.uuid4()
    org_id = uuid.uuid4()
    try:
        with Session(engine) as session:
            record_search_call(session, search_id, org_id, True, 10, 2)
        with Session(engine) as session:
            record_search_call(session, search_id, org_id, True, 5, 0)
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT request_limit, hit_count FROM analytics.search_calls WHERE search_id = :id"),
                {"id": search_id},
            ).all()
    finally:
        engine.dispose()

    assert rows == [(10, 2)]
