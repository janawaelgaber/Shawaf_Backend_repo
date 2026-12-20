"""SCRUM-92. No network access, new tables, or waiting for retry timers."""

import json
import logging
from contextlib import contextmanager, nullcontext
from http.client import InvalidURL
from unittest.mock import Mock
from uuid import uuid4

import pytest
from celery import Celery
from celery.exceptions import Reject, Retry

from ai.persistence.models import OutboxCallback
from ai.workers.celery_app import RetryablePipelineError, celery_app
from ai.workers.tasks import callbacks

ACCEPTED = {"data": {"accepted": True, "duplicate": False}}


@pytest.fixture
def row():
    return OutboxCallback(
        outbox_id=uuid4(),
        target_path="/internal/v1/live-events",
        body={"sequence": 1},
        sequence=1,
        state="pending",
    )


@pytest.fixture
def clock(monkeypatch):
    clock = Mock()
    clock.time.return_value = 1_000_000
    monkeypatch.setattr(callbacks, "time", clock)
    return clock


@pytest.fixture
def send(monkeypatch, row):
    post = Mock(return_value=(200, ACCEPTED))
    monkeypatch.setattr(callbacks, "_post_to_backend", post)

    @contextmanager
    def session():
        yield Mock(scalar=Mock(return_value=row), begin=Mock(return_value=nullcontext()))

    monkeypatch.setattr(callbacks, "new_session", session)
    return post


def run(row, **options):
    return callbacks.deliver.apply(args=[str(row.outbox_id)], throw=True, **options)


@pytest.mark.parametrize("duplicate", [False, True])
def test_receipt_and_repeated_delivery(row, send, duplicate):
    send.return_value = (200, {"data": {"accepted": True, "duplicate": duplicate}})
    run(row)
    run(row)
    send.assert_called_once_with(row.target_path, row.body)
    assert row.state == "delivered"


@pytest.mark.parametrize("code", [404, 409])
def test_terminal_response(row, send, code):
    send.return_value = (code, None)
    run(row)
    run(row)
    assert row.state == "failed"
    send.assert_called_once()


@pytest.mark.parametrize("status,body", [
    (500, None), (502, None), (503, None), (504, None),
    (200, None), (200, {"data": {"accepted": False, "duplicate": False}}),
    (200, {"data": {"accepted": True}}),
])
def test_pending_until_acceptance(row, send, status, body):
    send.return_value = (status, body)
    with pytest.raises(Retry) as retry:
        run(row)
    assert retry.value.when == 5
    assert row.state == "pending"


def test_unauthorized_is_logged_without_body(row, send, caplog):
    row.body["private"] = "not-for-logs"
    send.return_value = (401, None)
    with caplog.at_level(logging.WARNING), pytest.raises(Retry):
        run(row)
    assert row.state == "pending"
    assert "401" in caplog.text and str(row.outbox_id) in caplog.text
    assert "not-for-logs" not in caplog.text


@pytest.mark.parametrize("failure", [
    TimeoutError(), ConnectionResetError(), json.JSONDecodeError("bad response", "", 0)
])
def test_transport_or_receipt_error(row, send, failure):
    send.side_effect = failure
    with pytest.raises(Retry) as retry:
        run(row)
    assert retry.value.when == 5
    assert row.state == "pending"


def test_backoff_keeps_absolute_deadline_and_same_message(row, send, clock):
    send.return_value = (500, None)
    start = clock.time.return_value
    headers = {"trace": "keep"}
    for retries, expected in enumerate([5, 10, 20, 40, 80, 160, 320, 600, 600]):
        with pytest.raises(Retry) as retry:
            run(row, headers=headers, retries=retries)
        assert retry.value.when == expected
        sig = retry.value.sig
        assert list(sig.args) == [str(row.outbox_id)] and not sig.kwargs
        headers = sig.options["headers"]
        assert headers["trace"] == "keep"
        assert headers[callbacks.DEADLINE_HEADER] == start + 86400
        assert row.body == {"sequence": 1}
        clock.time.return_value += expected
    clock.time.return_value = start + 86398
    with pytest.raises(Retry) as last:
        run(row, headers=headers, retries=30)
    assert last.value.when == 2
    clock.time.return_value += 2
    send.reset_mock()
    run(row, headers=headers, retries=31)
    assert row.state == "failed"
    send.assert_not_called()


def test_timeout_crosses_deadline(row, send, clock):
    def timeout(*args):
        clock.time.return_value += 2
        raise TimeoutError()

    send.side_effect = timeout
    run(row, headers={callbacks.DEADLINE_HEADER: clock.time.return_value + 1})
    assert row.state == "failed"


def test_invalid_url_is_poison(row, send):
    send.side_effect = InvalidURL("invalid target")
    run(row)
    assert row.state == "failed"


def test_bad_payload_is_poison(row, send):
    row.body = []
    run(row)
    send.assert_not_called()
    assert row.state == "failed"


def test_publish_failure_preserves_delivery(row, send, monkeypatch):
    send.return_value = (500, None)
    monkeypatch.setattr(callbacks.deliver, "retry", Mock(side_effect=Reject("broker unavailable")))
    # Celery's eager tracer consumes Reject. Check the task's own decision.
    with pytest.raises(Reject) as rejected:
        callbacks.deliver.run(str(row.outbox_id))
    assert rejected.value.requeue
    assert row.state == "pending"


def test_only_explicit_transient_pipeline_exceptions_retry():
    # Stand-in for SCRUM-135. Never register a stub on the production app.
    app = Celery("test", broker="memory://", set_as_current=False)
    app.conf.task_annotations = celery_app.conf.task_annotations

    @app.task(name="pipeline.process_video", shared=False, lazy=False)
    def process_video(case):
        if case == "temporary":
            raise RetryablePipelineError()
        if case == "bad-input":
            raise ValueError("corrupt media")
        return {"failed_stage": "probe"}

    try:
        assert process_video.apply(args=["probe"], throw=True).get() == {"failed_stage": "probe"}
        with pytest.raises(ValueError):
            process_video.apply(args=["bad-input"], throw=True)
        for attempt in (0, 1):
            with pytest.raises(Retry) as retry:
                process_video.apply(args=["temporary"], retries=attempt, throw=True)
            assert retry.value.when == 2**attempt
    finally:
        app.close()


def test_worker_delivery_configuration():
    assert callbacks.deliver.acks_late
    assert callbacks.deliver.reject_on_worker_lost
    assert callbacks.deliver.max_retries is None
    assert celery_app.conf.task_routes["callbacks.deliver"]["queue"] == "callbacks"
