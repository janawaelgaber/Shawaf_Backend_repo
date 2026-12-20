from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool

from ai.api.security.hmac import verify_signature
from ai.contracts.api import SearchRequest, SearchResponse
from ai.contracts.errors import PackageError
from ai.contracts.packages import SearchHits
from ai.packages.search import search as search_package
from ai.persistence.repositories import record_search_call
from ai.persistence.session import new_session
from ai.pipeline.validation import check_search_hits


def package_http_error(error: PackageError) -> HTTPException:
    return HTTPException(status_code=error.http_status, detail=error.body())


def save_search_call(body: SearchRequest, hit_count: int) -> None:
    with new_session() as session:
        record_search_call(
            session,
            body.search_id,
            body.organization_id,
            body.include_tentative,
            body.limit,
            hit_count,
        )


router = APIRouter(
    prefix="/internal/v1",
    tags=["search"],
    dependencies=[Depends(verify_signature)],
)


@router.post("/search", response_model=SearchResponse)
async def post_search(body: SearchRequest) -> SearchResponse:
    try:
        found = await run_in_threadpool(
            search_package,
            body.query_text,
            body.authorized_video_ids,
            body.identity_reference,
            body.include_tentative,
            body.limit,
        )
    except PackageError as error:
        raise package_http_error(error)
    hits = check_search_hits(found.hits, body.authorized_video_ids, body.limit)
    await run_in_threadpool(save_search_call, body, len(hits))
    return SearchResponse(data=SearchHits(hits=hits))

