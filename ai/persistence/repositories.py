from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ai.persistence.models import SearchCall


def record_search_call(
    session: Session,
    search_id: UUID,
    organization_id: UUID,
    include_tentative: bool,
    request_limit: int,
    hit_count: int,
) -> None:
    statement = (
        insert(SearchCall)
        .values(
            search_id=search_id,
            organization_id=organization_id,
            include_tentative=include_tentative,
            request_limit=request_limit,
            hit_count=hit_count,
            called_at=datetime.now(timezone.utc),
        )
        .on_conflict_do_nothing(index_elements=["search_id"])
    )
    session.execute(statement)
    session.commit()
