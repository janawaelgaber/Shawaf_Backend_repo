import logging
import subprocess
from uuid import UUID

from boto3.exceptions import RetriesExceededError, S3UploadFailedError
from botocore.exceptions import BotoCoreError, ClientError

from ai.contracts.models.callbacks import ClipStatusCallback
from ai.media.clips import create_clip
from ai.media.probe import InvalidVideo
from ai.persistence.models import ClipJob
from ai.pipeline.jobs import processing_lock
from ai.workers.celery_app import celery_app
from ai.workers.tasks.callbacks import add_pending_callback, publish_callback

logger = logging.getLogger(__name__)


@celery_app.task(name="media.cut_clip")
def cut_clip(clip_job_id: str) -> None:
    key = UUID(clip_job_id)
    with processing_lock(key, kind="clip") as session:
        with session.begin():
            job = session.get(ClipJob, key)
            if job is None or job.state in ("ready", "failed"):
                return
            if job.state == "queued":
                job.state = "running"

        # A redelivery may resume a running row once its original worker exits.
        try:
            ref = create_clip(job)
        except (InvalidVideo, OSError, subprocess.CalledProcessError,
                ClientError, BotoCoreError, RetriesExceededError, S3UploadFailedError) as exc:
            logger.warning("Clip %s failed: %s", key, type(exc).__name__)
            ref = None

        with session.begin():
            job.clip_ref = ref
            job.state = "ready" if ref else "failed"
            message = ClipStatusCallback(
                clip_job_id=key, sequence=1, state=job.state, clip_ref=ref,
            )
            row = add_pending_callback(
                session, target_path=f"/internal/v1/clip-jobs/{key}/status",
                body=message.model_dump(mode="json"), sequence=message.sequence,
            )
    publish_callback(row["outbox_id"])
