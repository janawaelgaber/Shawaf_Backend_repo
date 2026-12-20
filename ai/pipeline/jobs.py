"""Serialize acceptance and worker reads for one job on PostgreSQL."""

from contextlib import contextmanager
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ai.persistence.models import Job
from ai.persistence.session import get_engine


def load_job(session: Session, job_id: UUID) -> Job | None:
    """Read inside a short transaction. SCRUM-135 should use this before downloading.

    The message can arrive just before the producer commits. The transaction
    lock makes a racing reader wait for commit or rollback. The next SELECT
    sees the committed row at PostgreSQL's default READ COMMITTED isolation.
    A lock-key collision only serializes two reads. Lookup uses the whole UUID.
    """
    key = int.from_bytes(job_id.bytes[:8], "big", signed=True)
    session.execute(select(func.pg_advisory_xact_lock(key)))
    return session.get(Job, job_id)


@contextmanager
def processing_lock(resource_id: UUID, *, kind: str = "video"):
    """One executor across short commits. PostgreSQL releases the lock on disconnect."""
    key = int.from_bytes(uuid5(NAMESPACE_URL, f"{kind}/{resource_id}").bytes[:8], "big", signed=True)
    with get_engine().connect() as connection:
        try:
            connection.execute(select(func.pg_advisory_lock(key)))
            connection.commit()
            with Session(bind=connection, expire_on_commit=False) as session:
                yield session
        finally:
            if not connection.invalidated:
                connection.rollback()
                connection.execute(select(func.pg_advisory_unlock(key)))
                connection.commit()
