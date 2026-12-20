"""SCRUM-135. Only the job ID travels on the queue."""

from datetime import datetime, timezone
from uuid import UUID

from boto3.exceptions import RetriesExceededError
from botocore.exceptions import BotoCoreError, ClientError, ConnectionError, HTTPClientError
from sqlalchemy import select

from ai.contracts.errors import PackageError
from ai.contracts.models.callbacks import CompletedCallback, FailedCallback, ProgressCallback
from ai.contracts.packages import IndexStatus
from ai.media import storage
from ai.media.probe import InvalidVideo, probe
from ai.packages.index import index_video
from ai.persistence.models import OutboxCallback
from ai.persistence.session import new_session
from ai.pipeline.jobs import load_job, processing_lock
from ai.workers.celery_app import RetryablePipelineError
from ai.workers.tasks.callbacks import add_pending_callback, publish_callback


def _record(session, job_id, kind, model, sequence, **fields):
    target = f"/internal/v1/processing-jobs/{job_id}/{kind}"
    previous = session.scalar(select(OutboxCallback).where(
        OutboxCallback.target_path == target, OutboxCallback.sequence == sequence,
    ))
    if previous is not None:
        return
    message = model(job_id=job_id, sequence=sequence, sent_at=datetime.now(timezone.utc), **fields)
    row = add_pending_callback(
        session, target_path=target, body=message.model_dump(mode="json"), sequence=sequence,
    )
    session.commit()
    publish_callback(row["outbox_id"])


def process_video(job_id: UUID, *, can_retry: bool) -> None:
    with new_session() as session, session.begin():
        job = load_job(session, job_id)
        if job is None:
            return  # A rolled-back submission must never access object storage.

    with processing_lock(job_id) as session:
        prefix = f"/internal/v1/processing-jobs/{job_id}"
        terminal = session.scalar(select(OutboxCallback.outbox_id).where(
            OutboxCallback.target_path.in_([prefix + "/completed", prefix + "/failed"])
        ))
        session.commit()
        if terminal:
            return

        _record(session, job_id, "progress", ProgressCallback, 1, stage="probe")
        stage = "probe"
        try:
            with storage.download(job.media_ref) as path:
                info = probe(path)
                _record(session, job_id, "progress", ProgressCallback, 2, stage="index")
                stage = "index"
                result = index_video(str(path), job.video_id, job.organization_id, job.camera_id)
                if result.status == IndexStatus.COMPLETED:
                    _record(session, job_id, "completed", CompletedCallback, 3, media_info=info)
                    return
                error = result.error or "PIPELINE_UNAVAILABLE"
        except InvalidVideo:
            error = "VALIDATION_FAILED"
        except PackageError as exc:
            error = exc.code
        except (BotoCoreError, ClientError, RetriesExceededError, OSError) as exc:
            transient = isinstance(exc, (ConnectionError, HTTPClientError, RetriesExceededError, TimeoutError))
            if isinstance(exc, ClientError):
                transient = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0) >= 500
            if transient and can_retry and stage == "probe":
                raise RetryablePipelineError("Temporary object read failure") from exc
            error = "PIPELINE_UNAVAILABLE"

        _record(session, job_id, "failed", FailedCallback, 2 if stage == "probe" else 3,
                failed_stage=stage, error=error)
