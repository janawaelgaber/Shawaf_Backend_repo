from uuid import UUID

from ai.contracts.errors import PackageError
from ai.contracts.packages import PackageMode, SearchHit, SearchHits
from ai.pipeline.validation import check_search_hits, get_mode, guarded, load_vendor


def search(
    query_text: str,
    authorized_video_ids: list[UUID],
    identity_reference: str | None,
    include_tentative: bool,
    limit: int,
) -> SearchHits:
    if get_mode() is PackageMode.UNCONNECTED or not authorized_video_ids:
        return SearchHits(hits=[])
    if limit < 1:
        raise PackageError("VALIDATION_FAILED", "limit must be at least 1")
    authorized = list(authorized_video_ids)
    vendor = load_vendor("search")

    def run() -> list[SearchHit]:
        raw = vendor.search(query_text, authorized, identity_reference, include_tentative, limit)
        return [SearchHit.model_validate(hit, from_attributes=True) for hit in raw]

    return SearchHits(hits=check_search_hits(guarded(run), authorized, limit))
