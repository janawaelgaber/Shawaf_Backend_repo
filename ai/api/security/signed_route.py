from uuid import UUID

from fastapi import HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from ai.contracts.errors import ERROR_CODES


def error_response(code: str) -> JSONResponse:
    return JSONResponse(status_code=ERROR_CODES[code], content={"error": {"code": code}})


class SignedRoute(APIRoute):
    """NestJS reads error.code. Keep this envelope on signed job and stream endpoints."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def signed_request(request: Request) -> Response:
            try:
                UUID(request.headers.get("X-Request-Id", ""))
            except ValueError:
                return error_response("INVALID_SIGNATURE")
            try:
                return await handler(request)
            except HTTPException as exc:
                if exc.status_code == ERROR_CODES["INVALID_SIGNATURE"]:
                    return error_response("INVALID_SIGNATURE")
                raise
            except RequestValidationError as exc:
                if any(e["loc"][0] == "header" for e in exc.errors()):
                    return error_response("INVALID_SIGNATURE")
                return error_response("VALIDATION_FAILED")

        return signed_request
