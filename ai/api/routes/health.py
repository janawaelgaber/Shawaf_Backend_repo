import os
from contextlib import closing

import boto3
from botocore.config import Config
import psycopg
import redis

from fastapi import APIRouter
router = APIRouter()

# SCRUM-16 allows one second per readiness check. Client timeouts cover individual
# operations, so the full Postgres, Redis, or MinIO probe can take longer.
# Measure each probe end to end under slow responses before tuning its timeouts.
def _up(check) -> str:
    try:
        check()
        return "up"
    except Exception:
        return "down"


def _check_postgres() -> None:
    url = os.getenv("AI_DATABASE_URL", "postgresql://shawaf_ai:shawaf_ai@postgres:5432/shawaf")
    with psycopg.connect(url.replace("postgresql+psycopg://", "postgresql://"), connect_timeout=1) as db:
        db.execute("SELECT 1")


def _check_redis() -> None:
    with redis.Redis.from_url(
        os.getenv("CELERY_BROKER_URL", "redis://redis:6379/0"),
        socket_connect_timeout=1, socket_timeout=1,
    ) as client:
        client.ping()


def _check_bucket() -> None:
    client = boto3.client(
        "s3",
        endpoint_url=os.getenv("S3_ENDPOINT_URL", "http://minio:9000"),
        aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID", "shawaf_local"),
        aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY", "shawaf_local"),
        region_name="us-east-1",
        config=Config(
            connect_timeout=1,
            read_timeout=1,
            retries={"total_max_attempts": 1},
            s3={"addressing_style": "path"},
        ),
    )
    with closing(client):
        client.head_bucket(Bucket=os.getenv("S3_BUCKET", "shawaf-media"))

@router.get("/internal/v1/health/live")
def health_live():
    return {"data":{"status":"ok"}}

@router.get("/internal/v1/health/ready")
def health_ready():
    return {"data": {
                     "postgres": _up(_check_postgres),
                     "redis": _up(_check_redis),
                     "bucket": _up(_check_bucket),
                   }
           }