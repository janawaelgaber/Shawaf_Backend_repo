"""SCRUM-28. Check the exact bytes signed by the NestJS client."""

import hmac
import os
import time

from fastapi import Header, HTTPException, Request

from ai.contracts.errors import ERROR_CODES
from ai.contracts.hmac import sign


def invalid_signature() -> HTTPException:
    return HTTPException(
        status_code=ERROR_CODES["INVALID_SIGNATURE"],
        detail={"code": "INVALID_SIGNATURE", "message": "invalid service signature"},
    )


async def verify_signature(
    request: Request,
    x_shawaf_service: str | None = Header(None),
    x_shawaf_timestamp: str | None = Header(None),
    x_shawaf_signature: str | None = Header(None),
    x_request_id: str | None = Header(None),
) -> None:
    secret = os.environ.get("NEST_TO_AI_HMAC_SECRET", "")
    # Missing authentication headers must yield INVALID_SIGNATURE before body validation.
    if not secret or not x_request_id or not x_shawaf_signature or not x_shawaf_timestamp:
        raise invalid_signature()
    if x_shawaf_service != "backend" or not x_shawaf_timestamp.isascii() or not x_shawaf_timestamp.isdecimal():
        raise invalid_signature()
    if len(x_shawaf_timestamp) > 16 or abs(int(time.time()) - int(x_shawaf_timestamp)) > 300:
        raise invalid_signature()
    expected = sign(secret, x_shawaf_timestamp, request.method, request.url.path, await request.body())
    if not hmac.compare_digest(f"v1={expected}".encode(), x_shawaf_signature.encode()):
        raise invalid_signature()
