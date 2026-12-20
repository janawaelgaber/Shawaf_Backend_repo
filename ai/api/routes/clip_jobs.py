"""Phase 1 clip acceptance. The callback reports the terminal state."""

from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from boto3.exceptions import RetriesExceededError
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, Response
from kombu.exceptions import OperationalError
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from redis.exceptions import RedisError
from sqlalchemy import Text, cast, select

from ai.api.security.hmac import verify_signature
from ai.api.security.signed_route import SignedRoute, error_response
from ai.media import storage
from ai.media.probe import InvalidVideo, probe
from ai.persistence.models import ClipJob, Job, OutboxCallback
from ai.pipeline.jobs import processing_lock
from ai.workers.celery_app import celery_app

router = APIRouter(prefix="/internal/v1", tags=["clips"], route_class=SignedRoute,
                   dependencies=[Depends(verify_signature)])


class ClipRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    clip_job_id: UUID
    organization_id: UUID
    result_id: UUID
    video_id: UUID
    media_ref: str
    playback_start_ms: StrictInt = Field(ge=0, lt=2**31)
    playback_end_ms: StrictInt = Field(ge=0, lt=2**31)
    encoding_profile: Literal["h264_720p"]


def duration_ms(session, body: ClipRequest) -> int:
    # Reuse the trusted completed probe for this exact tenant and object.
    completed = session.scalar(
        select(OutboxCallback.body)
        .join(Job, OutboxCallback.target_path ==
              "/internal/v1/processing-jobs/" + cast(Job.job_id, Text) + "/completed")
        .where(Job.organization_id == body.organization_id, Job.video_id == body.video_id,
               Job.media_ref == body.media_ref)
        .order_by(Job.requested_at.desc()).limit(1)
    )
    if completed:
        return completed["media_info"]["duration_ms"]
    with storage.download(body.media_ref) as path:
        return probe(path).duration_ms


@router.post("/clip-jobs", status_code=202, responses={200: {}, 400: {}, 401: {}})
def submit_clip(body: ClipRequest, response: Response):
    key = body.clip_job_id
    queued = {"data": {"clip_job_id": key, "state": "queued"}}
    with processing_lock(key, kind="clip") as session, session.begin():
        existing = session.get(ClipJob, key)
        if existing is not None:
            # Identity is immutable. Never expose a different tenant's clip.
            if existing.organization_id != body.organization_id:
                return error_response("VALIDATION_FAILED")
            if existing.state == "ready":
                response.status_code = 200
                return {"data": {"clip_job_id": key, "state": "ready", "clip_ref": existing.clip_ref}}
            return queued

        start, end = body.playback_start_ms, body.playback_end_ms
        if not 0 < end - start <= 120000:
            return error_response("VALIDATION_FAILED")
        try:
            if end > duration_ms(session, body):
                return error_response("VALIDATION_FAILED")
        except InvalidVideo:
            return error_response("VALIDATION_FAILED")
        except (ClientError, BotoCoreError, RetriesExceededError, OSError):
            return error_response("PIPELINE_UNAVAILABLE")

        session.add(ClipJob(**body.model_dump(), state="queued", clip_ref=None,
                            accepted_at=datetime.now(timezone.utc)))
        session.flush()
        try:
            celery_app.send_task("media.cut_clip", args=[str(key)], retry=False)
        except (OperationalError, RedisError, OSError):
            session.rollback()
            return error_response("PIPELINE_UNAVAILABLE")
        return queued
