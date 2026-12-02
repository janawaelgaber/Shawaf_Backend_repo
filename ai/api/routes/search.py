import hmac
import os
import time

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.exc import SQLAlchemyError

from ai.contracts.api import SearchRequest, SearchResponse
from ai.contracts.errors import ERROR_CODES, PackageError
from ai.contracts.hmac import sign
from ai.contracts.packages import SearchHits
from ai.packages.search import search as search_package
from ai.persistence.repositories import record_search_call
from ai.persistence.session import new_session
from ai.pipeline.validation import check_search_hits


def package_http_error(error: PackageError) -> HTTPException:
    return HTTPException(status_code=error.http_status, detail=error.body())


def invalid_signature() -> HTTPException:
    return HTTPException(
        status_code=ERROR_CODES["INVALID_SIGNATURE"],
        detail={"code": "INVALID_SIGNATURE", "message": "invalid service signature"},
    )


async def verify_signature(
    request: Request,
    x_shawaf_service: str = Header(...),
    x_shawaf_timestamp: str = Header(...),
    x_shawaf_signature: str = Header(...),
    x_request_id: str = Header(...),
) -> None:
    secret = os.environ.get("NEST_TO_AI_HMAC_SECRET", "")
    if not secret or x_shawaf_service != "backend" or not x_shawaf_timestamp.isascii() or not x_shawaf_timestamp.isdecimal():
        raise invalid_signature()
    if len(x_shawaf_timestamp) > 16 or abs(int(time.time()) - int(x_shawaf_timestamp)) > 300:
        raise invalid_signature()
    expected = sign(secret, x_shawaf_timestamp, request.method, request.url.path, await request.body())
    if not hmac.compare_digest(f"v1={expected}".encode(), x_shawaf_signature.encode()):
        raise invalid_signature()


def save_search_call(body: SearchRequest, hit_count: int) -> None:
    if not os.environ.get("AI_DATABASE_URL"):
        return
    try:
        session = new_session()
        try:
            record_search_call(
                session,
                body.search_id,
                body.organization_id,
                body.include_tentative,
                body.limit,
                hit_count,
            )
        finally:
            session.close()
    except SQLAlchemyError:
        return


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

