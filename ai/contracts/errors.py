"""Codes named by the current tickets. Do not add STALE_CALLBACK or IDEMPOTENCY_KEY_REUSED."""

ERROR_CODES = {
    "INVALID_CREDENTIALS": 401,
    "ACCOUNT_DISABLED": 401,
    "RATE_LIMITED": 429,
    "INVITE_NOT_ALLOWED": 403,
    "CAMERA_NOT_FOUND": 404,
    "INVALID_SIGNATURE": 401,
    "JOB_CONFLICT": 409,
    "JOB_NOT_FOUND": 404,
    "PIPELINE_UNAVAILABLE": 503,
    "VALIDATION_FAILED": 400,
    "LIVE_STREAM_CONFLICT": 409,
    "MODELS_NOT_CONNECTED": 503,
}


class PackageError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message

    @property
    def http_status(self) -> int:
        return ERROR_CODES[self.code]

    def body(self) -> dict:
        return {"code": self.code, "message": self.message}
