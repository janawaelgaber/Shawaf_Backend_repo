"""SCRUM-134. Accept a signed job without fetching media or running inference."""

from datetime import datetime, timezone
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Response
from fastapi.responses import JSONResponse
from kombu.exceptions import OperationalError
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictInt, field_validator
from redis.exceptions import RedisError
from sqlalchemy import select

from ai.api.security.hmac import verify_signature
from ai.api.security.signed_route import SignedRoute, error_response
from ai.contracts.models.processing_job import ProcessingJobRequest
from ai.persistence.models import Job, Run
from ai.persistence.session import new_session
from ai.pipeline.jobs import load_job
from ai.workers.dispatch import enqueue_video


class ProcessingJob(ProcessingJobRequest):
    # Narrow the generated model to the signed v1 contract. Required but nullable.
    model_config = ConfigDict(extra="forbid")
    recorded_start_utc: AwareDatetime | None
    pipeline_version: Literal["v1"]
    # PostgreSQL BIGINT and INTEGER. Reject overflow before flushing the row.
    size_bytes: StrictInt = Field(ge=-(2**63), lt=2**63)
    attempt: StrictInt = Field(ge=1, lt=2**31)

    @field_validator("requested_at", "recorded_start_utc", mode="before")
    @classmethod
    def check_timestamp_type(cls, value):
        if value is not None and not isinstance(value, str):
            raise ValueError("Expected a date-time string")
        return value


class JobAccepted(BaseModel):
    job_id: UUID
    processing_run_id: UUID
    accepted_at: AwareDatetime
    state: Literal["queued"] = "queued"


class Receipt(BaseModel):
    data: JobAccepted


router = APIRouter(
    prefix="/internal/v1",
    tags=["processing"],
    dependencies=[Depends(verify_signature)],
    route_class=SignedRoute,
)


@router.post(
    "/processing-jobs",
    status_code=202,
    response_model=Receipt,
    responses={200: {"model": Receipt}, 400: {}, 401: {}, 409: {}, 503: {}},
)
def submit_processing_job(body: ProcessingJob, response: Response) -> Receipt | JSONResponse:
    # A sync handler keeps blocking SQLAlchemy and Celery I/O off the event loop.
    with new_session() as session, session.begin():
        job = load_job(session, body.job_id)
        if job is not None:
            if (
                job.organization_id != body.organization_id
                or job.video_id != body.video_id
                or job.camera_id != body.camera_id
                or job.media_ref != body.media_ref
            ):
                return error_response("JOB_CONFLICT")
            run = session.execute(select(Run).where(Run.job_id == job.job_id)).scalar_one()
            response.status_code = 200
        else:
            run = Run(
                job_id=body.job_id,
                processing_run_id=uuid4(),
                accepted_at=datetime.now(timezone.utc),
            )
            session.add_all([Job(**body.model_dump()), run])
            session.flush()
            try:
                enqueue_video(body.job_id)
            except (RedisError, OperationalError, OSError):
                # No receipt on a failed publish. A NestJS retry can accept it.
                session.rollback()
                return error_response("PIPELINE_UNAVAILABLE")

        return Receipt(
            data=JobAccepted(
                job_id=run.job_id,
                processing_run_id=run.processing_run_id,
                accepted_at=run.accepted_at.astimezone(timezone.utc),
            )
        )
