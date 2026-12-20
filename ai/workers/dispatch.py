"""Publish the SCRUM-135 task using the SCRUM-45 worker heartbeats."""

import json
from datetime import datetime, timezone
from uuid import UUID

from redis import Redis
from redis.backoff import NoBackoff
from redis.retry import Retry

from ai.workers.celery_app import celery_app
from ai.workers.queues import HEARTBEAT_SECONDS, PIPELINE_GPU, processing_queue


def gpu_worker_available(client: Redis) -> bool:
    # Heartbeat keys survive shutdown. Allow one missed update for timer jitter.
    for key in client.scan_iter(match="worker:*"):
        raw = client.get(key)
        if not raw:
            continue
        try:
            heartbeat = json.loads(raw)
            queues = heartbeat["queues"]
            if not isinstance(queues, list) or PIPELINE_GPU not in queues:
                continue
            seen = datetime.fromisoformat(heartbeat["seen_at"])
            age = (datetime.now(timezone.utc) - seen).total_seconds()
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= age <= 2 * HEARTBEAT_SECONDS:
            return True
    return False


def enqueue_video(job_id: UUID) -> None:
    with Redis.from_url(
        celery_app.conf.broker_url,
        socket_connect_timeout=1,
        socket_timeout=1,
        retry=Retry(NoBackoff(), 0),
    ) as client:
        queue = processing_queue(gpu_available=gpu_worker_available(client))
    # SCRUM-132 owns HTTP retries. Do not resend a publish in this request.
    celery_app.send_task(
        "pipeline.process_video", args=[str(job_id)], queue=queue, retry=False
    )
