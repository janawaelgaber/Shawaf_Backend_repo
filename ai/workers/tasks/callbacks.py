"""SCRUM-93 outbox writes and SCRUM-92 delivery retries."""

import json
import logging
import os
import time
from collections.abc import Callable
from http.client import HTTPConnection, HTTPException, InvalidURL
from uuid import UUID, uuid4

from celery.exceptions import Reject
from celery.utils.time import get_exponential_backoff_interval
from sqlalchemy import select
from sqlalchemy.orm import Session

from ai.contracts.hmac import sign
from ai.persistence.models import OutboxCallback
from ai.persistence.session import new_session
from ai.workers.celery_app import celery_app

logger = logging.getLogger(__name__)

RETRY_WINDOW = 24 * 60 * 60
FIRST_RETRY = 5
# Use Celery's usual backoff cap. Long ETAs can exceed Redis visibility time.
MAX_BACKOFF = 600
DEADLINE_HEADER = "shawaf_callback_deadline"


def add_pending_callback(
    session: Session,
    *,
    target_path: str,
    body: dict,
    sequence: int,
) -> dict:
    row = OutboxCallback(
        outbox_id=uuid4(),
        target_path=target_path,
        body=body,
        sequence=sequence,
        state="pending",
    )
    session.add(row)

    return {
        "outbox_id": row.outbox_id,
        "target_path": row.target_path,
        "sequence": row.sequence,
        "state": row.state,
    }


def apply_callback_response(
    row: OutboxCallback,
    *,
    status_code: int,
    response_body: object,
) -> None:
    if row.state != "pending":
        return
    if status_code == 401:
        logger.warning("Callback %s received 401, check service signing configuration", row.outbox_id)
    elif status_code in (404, 409):
        row.state = "failed"
        logger.warning("Callback %s failed with HTTP %s", row.outbox_id, status_code)
    elif 200 <= status_code < 300 and isinstance(response_body, dict):
        # SCRUM-93 requires an accepted receipt, including duplicate acceptance.
        receipt = response_body.get("data")
        if (
            isinstance(receipt, dict)
            and receipt.get("accepted") is True
            and isinstance(receipt.get("duplicate"), bool)
        ):
            row.state = "delivered"


def deliver_pending_callback(
    row: OutboxCallback,
    *,
    post_callback: Callable[[str, dict], tuple[int, object]],
) -> None:
    if row.state != "pending":
        return

    try:
        status_code, response_body = post_callback(row.target_path, row.body)
    except InvalidURL:
        row.state = "failed"
        logger.error("Invalid callback target for %s", row.outbox_id)
        return
    except (OSError, HTTPException, json.JSONDecodeError, UnicodeDecodeError) as exc:
        # The backend may have accepted the original sequence before disconnecting.
        logger.warning("Callback %s: %s", row.outbox_id, type(exc).__name__)
        return
    apply_callback_response(row, status_code=status_code, response_body=response_body)


def _post_to_backend(path: str, body: dict) -> tuple[int, object]:
    raw = json.dumps(body, separators=(",", ":")).encode("utf-8")
    timestamp = str(int(time.time()))
    signature = sign(os.environ["AI_TO_NEST_HMAC_SECRET"], timestamp, "POST", path, raw)
    headers = {
        "Content-Type": "application/json",
        "X-Shawaf-Service": "inference",
        "X-Shawaf-Timestamp": timestamp,
        "X-Shawaf-Signature": f"v1={signature}",
        "X-Request-Id": str(uuid4()),
    }
    connection = HTTPConnection(os.getenv("NEST_CALLBACK_HOST", "backend"), 4000, timeout=10)
    try:
        connection.request("POST", path, body=raw, headers=headers)
        response = connection.getresponse()
        if 200 <= response.status < 300:
            return response.status, json.load(response)
        return response.status, None
    finally:
        connection.close()


def _attempt(outbox_id: UUID, deadline: float) -> bool:
    """Return True only if a retry is needed. Commit before publishing it."""
    with new_session() as session, session.begin():
        row = session.scalar(
            select(OutboxCallback)
            .where(OutboxCallback.outbox_id == outbox_id)
            .with_for_update()
        )
        if row is None:
            logger.error("Missing outbox row %s", outbox_id)
            return False
        if row.state != "pending":
            return False
        if not isinstance(row.body, dict) or not row.target_path.startswith("/"):
            row.state = "failed"
            logger.error("Malformed outbox row %s", outbox_id)
            return False
        if time.time() < deadline:
            deliver_pending_callback(row, post_callback=_post_to_backend)
        if row.state == "pending" and time.time() >= deadline:
            row.state = "failed"
            logger.error("Callback %s exhausted its delivery window", outbox_id)
        return row.state == "pending"


@celery_app.task(name="callbacks.deliver", bind=True, max_retries=None)
def deliver(self, outbox_id: str) -> None:
    # Keep the absolute deadline across retries without changing the signed body.
    # Do not use Celery expires: a discarded task cannot mark the row failed.
    headers = dict(self.request.headers or {})
    deadline = headers.setdefault(DEADLINE_HEADER, time.time() + RETRY_WINDOW)
    if not _attempt(UUID(outbox_id), deadline):
        return

    delay = get_exponential_backoff_interval(
        factor=FIRST_RETRY,
        retries=self.request.retries,
        maximum=MAX_BACKOFF,
        full_jitter=False,
    )
    # The last wake-up marks the row failed without sending another request.
    countdown = min(delay, max(0, deadline - time.time()))
    try:
        raise self.retry(countdown=countdown, headers=headers)
    except Reject as exc:
        # Celery rejects the current delivery when it cannot publish a retry.
        # Requeue the original instead of abandoning a pending row.
        raise Reject(exc.reason, requeue=True) from exc


def publish_callback(outbox_id: UUID) -> None:
    """Publish the identifier only after the producer commits its outbox row."""
    deliver.delay(str(outbox_id))
