"""Runtime status only. No leases, images, credentials or stream URLs."""

from redis import Redis
from redis.exceptions import RedisError

from ai.workers.celery_app import celery_app
from ai.workers.queues import HEARTBEAT_SECONDS


def status_key(camera):
    return f"live:open:{camera.camera_id}:{camera.config_version}:{camera.worker_id}"


def report(camera, opened: bool):
    try:
        with Redis.from_url(celery_app.conf.broker_url) as client:
            if opened:
                client.set(status_key(camera), "1", ex=int(2 * HEARTBEAT_SECONDS))
            else:
                client.delete(status_key(camera))
    except RedisError:
        # An expired status reads as closed. Ownership stays in PostgreSQL.
        pass


def active_keys(cameras):
    keys = [status_key(c) for c in cameras if c.monitoring == "on" and c.worker_id]
    if not keys:
        return set()
    try:
        with Redis.from_url(celery_app.conf.broker_url) as client:
            return {k for k, value in zip(keys, client.mget(keys)) if value}
    except RedisError:
        return set()
