import logging
from typing import Any
from uuid import UUID

from ai.contracts.errors import PackageError
from ai.contracts.packages import PackageMode, SearchHits
from ai.pipeline.validation import check_search_hits, get_mode, guarded, load_vendor

_LOG = logging.getLogger(__name__)


def warm_search_encoder() -> None:
    """Load verified weights and initialize the text kernels outside the request deadline."""
    if get_mode() is PackageMode.UNCONNECTED:
        return
    load_vendor("search")
    from ai.packages.vendor.nlp.encoder import get_encoder

    get_encoder().text([""])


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
    authorized = [UUID(str(video_id)) for video_id in authorized_video_ids]
    vendor = load_vendor("search")
    # The package compares ids as text.
    allowed = [str(video_id) for video_id in authorized]
    space_mismatch = getattr(vendor, "SpaceMismatch", None)

    def run() -> list[Any]:
        try:
            raw = vendor.search(query_text, allowed, identity_reference, include_tentative, limit)
        except Exception as error:
            if space_mismatch is not None and isinstance(error, space_mismatch):
                # SCRUM-49: a mismatched embedding space is an error, never a hit.
                # D3: no new field or HTTP code; log the typed error and return no hits.
                _LOG.error("EMBEDDING_SPACE_MISMATCH: stored vectors do not match the text model")
                return []
            raise
        if not isinstance(raw, list):
            raise ValueError("search package must return a list of hits")
        return raw

    # Each hit is checked on its own; a malformed one is dropped, not the whole answer.
    return SearchHits(hits=check_search_hits(guarded(run), authorized, limit))
