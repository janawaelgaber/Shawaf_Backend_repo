from uuid import UUID

from ai.pipeline.runner import process_video
from ai.workers.celery_app import celery_app


@celery_app.task(bind=True, name="pipeline.process_video")
def process(self, job_id: str) -> None:
    process_video(UUID(job_id), can_retry=self.request.retries < self.max_retries)
