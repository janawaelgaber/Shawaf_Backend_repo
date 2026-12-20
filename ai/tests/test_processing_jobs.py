"""SCRUM-134. Integration cases require a migrated disposable PostgreSQL database."""

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from unittest.mock import MagicMock, Mock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from kombu.exceptions import OperationalError
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import sessionmaker

from ai.api.main import app
from ai.api.routes import processing_jobs as route
from ai.contracts.hmac import sign
from ai.persistence.models import Job, Run
from ai.workers import dispatch

PATH = "/internal/v1/processing-jobs"
SECRET = "scrum134-test"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("NEST_TO_AI_HMAC_SECRET", SECRET)
    with TestClient(app) as api:
        yield api


@pytest.fixture
def job():
    return {
        "job_id": str(uuid4()),
        "organization_id": str(uuid4()),
        "video_id": str(uuid4()),
        "camera_id": str(uuid4()),
        "media_ref": "videos/example.mp4",
        "content_type": "video/mp4",
        "size_bytes": 50000,
        "recorded_start_utc": None,
        "pipeline_version": "v1",
        "attempt": 1,
        "requested_at": "2026-11-20T09:00:00Z",
    }


def submit(client, job, *, secret=SECRET, offset=0, headers=None):
    raw = json.dumps(job, indent=2).encode()
    timestamp = str(int(time.time()) + offset)
    signature = sign(secret, timestamp, "POST", PATH, raw)
    signed = {
        "Content-Type": "application/json",
        "X-Shawaf-Service": "backend",
        "X-Shawaf-Timestamp": timestamp,
        "X-Shawaf-Signature": "v1=" + signature,
        "X-Request-Id": str(uuid4()),
    }
    signed.update(headers or {})
    return client.post(PATH, content=raw, headers=signed)


@pytest.mark.parametrize("kwargs", [
    {"secret": "wrong"},
    {"offset": -301},
    {"offset": 310},
    {"headers": {"X-Shawaf-Service": "inference"}},
    {"headers": {"X-Request-Id": "bad-id"}},
    {"headers": {"X-Shawaf-Signature": ""}},
])
def test_rejects_untrusted_requests(client, job, kwargs):
    result = submit(client, job, **kwargs)
    assert result.status_code == 401
    assert result.json()["error"]["code"] == "INVALID_SIGNATURE"


def test_missing_headers(client, job):
    result = client.post(PATH, json=job)
    assert result.status_code == 401


@pytest.mark.parametrize("bad", [
    {"pipeline_version": "v2"},
    {"attempt": 0},
    {"attempt": True},
    {"size_bytes": 2**63},
    {"recorded_start_utc": 99},
    {"query_text": "internal search only"},
    {"requested_at": "not a date"},
    {"size_bytes": "123"},
])
def test_invalid_job(client, job, bad):
    response = submit(client, {**job, **bad})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "VALIDATION_FAILED"


def test_recorded_start_required_but_nullable(client, job):
    del job["recorded_start_utc"]
    assert submit(client, job).status_code == 400


@pytest.mark.parametrize(("queue", "age", "expected"), [
    ("pipeline.gpu", 1, "pipeline.gpu"),
    ("pipeline.gpu", 3600, "pipeline.cpu"),
    ("pipeline.cpu", 1, "pipeline.cpu"),
])
def test_dispatch(monkeypatch, queue, age, expected):
    client = Mock()
    client.scan_iter.return_value = [b"worker:a", b"worker:b"]
    seen = datetime.now(timezone.utc) - timedelta(seconds=age)
    client.get.side_effect = [b"bad", json.dumps({"queues": [queue], "seen_at": seen.isoformat()})]
    redis = MagicMock()
    redis.return_value.__enter__.return_value = client
    monkeypatch.setattr(dispatch.Redis, "from_url", redis)
    send = Mock()
    monkeypatch.setattr(dispatch.celery_app, "send_task", send)
    job_id = uuid4()
    dispatch.enqueue_video(job_id)
    send.assert_called_once_with(
        "pipeline.process_video", args=[str(job_id)], queue=expected, retry=False
    )


@pytest.fixture
def db(monkeypatch, job):
    url = os.getenv("SCRUM134_TEST_DATABASE_URL")
    if not url:
        pytest.skip("set SCRUM134_TEST_DATABASE_URL to a disposable migrated database")
    engine = create_engine(url)
    assert engine.url.database.endswith("_test")
    sessions = sessionmaker(engine)
    monkeypatch.setattr(route, "new_session", sessions)
    job_id = UUID(job["job_id"])
    try:
        yield sessions
    finally:
        with sessions.begin() as session:
            session.execute(delete(Run).where(Run.job_id == job_id))
            session.execute(delete(Job).where(Job.job_id == job_id))
        engine.dispose()


@pytest.fixture
def publish(monkeypatch):
    send = Mock()
    monkeypatch.setattr(route, "enqueue_video", send)
    return send


def test_accept_and_replay(client, job, db, publish):
    first = submit(client, job)
    again = submit(client, job)
    assert (first.status_code, again.status_code) == (202, 200)
    assert first.json() == again.json()
    job_id = UUID(job["job_id"])
    publish.assert_called_once_with(job_id)
    with db() as session:
        stored = session.get(Job, job_id)
        assert stored.recorded_start_utc is None
        assert stored.media_ref == job["media_ref"]
        run = session.scalars(select(Run).where(Run.job_id == job_id)).one()
        data = first.json()["data"]
        assert datetime.fromisoformat(data["accepted_at"]) == run.accepted_at
        assert data == {
            "state": "queued",
            "job_id": str(job_id),
            "processing_run_id": str(run.processing_run_id),
            "accepted_at": data["accepted_at"],
        }


@pytest.mark.parametrize("field", ["video_id", "media_ref", "organization_id", "camera_id"])
def test_rejects_conflict(client, job, db, publish, field):
    assert submit(client, job).status_code == 202
    result = submit(client, {**job, field: str(uuid4())})
    assert result.status_code == 409
    assert result.json()["error"]["code"] == "JOB_CONFLICT"
    publish.assert_called_once()


@pytest.mark.parametrize("failure", [RedisConnectionError, OperationalError])
def test_broker_failure_rolls_back_both_rows(client, job, db, publish, failure):
    publish.side_effect = failure("offline")
    result = submit(client, job)
    assert result.status_code == 503
    assert result.json()["error"]["code"] == "PIPELINE_UNAVAILABLE"
    job_id = UUID(job["job_id"])
    with db() as session:
        assert session.get(Job, job_id) is None
        assert session.scalar(select(Run).where(Run.job_id == job_id)) is None
    publish.side_effect = None
    assert submit(client, job).status_code == 202


def test_concurrent_requests(client, job, db, publish):
    start = Barrier(2)

    def request():
        start.wait()
        return submit(client, job)

    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [pool.submit(request) for _ in range(2)]
        first, second = (call.result() for call in calls)
    assert sorted([first.status_code, second.status_code]) == [200, 202]
    assert first.json() == second.json()
    publish.assert_called_once()


def test_consumer_can_read_data_after_early_delivery(client, job, db, publish):
    # Simulate SCRUM-135 receiving the message while enqueue_video is still running.
    def consume(job_id):
        with db.begin() as session:
            return route.load_job(session, job_id).media_ref

    with ThreadPoolExecutor(max_workers=1) as pool:
        reads = []
        publish.side_effect = lambda job_id: reads.append(pool.submit(consume, job_id))
        assert submit(client, job).status_code == 202
        assert reads[0].result(timeout=5) == job["media_ref"]


def test_timestamp_and_receipt_survive_replay(client, job, db, publish):
    job["recorded_start_utc"] = "2026-11-20T11:00:00+02:00"
    first = submit(client, job)
    assert first.status_code == 202
    publish.side_effect = RedisConnectionError("offline")
    replay = submit(client, job)
    assert replay.status_code == 200
    assert replay.json() == first.json()
    publish.assert_called_once()
    with db() as session:
        stored = session.get(Job, UUID(job["job_id"]))
        assert stored.recorded_start_utc == datetime.fromisoformat(job["recorded_start_utc"])
