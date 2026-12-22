import logging
from pathlib import Path
from uuid import UUID

from ai.contracts.errors import PackageError
from ai.contracts.packages import IndexResult, IndexStatus, PackageMode
from ai.packages import tracks
from ai.pipeline.validation import check_index_result, get_mode, guarded, load_vendor

_LOG = logging.getLogger(__name__)


def _vendor_failure_code(error: Exception) -> str | None:
    """The typed code of the index package's own failure (CORRUPT_FRAME, VIDEO_NOT_FOUND, ...)."""
    try:
        from ai.packages.vendor.nlp.errors import IndexFailure
    except ImportError:
        return None
    if isinstance(error, IndexFailure) and isinstance(error.code, str) and error.code:
        return error.code
    return None


def index_video(video_path: str, video_id: UUID, organization_id: UUID, camera_id: UUID) -> IndexResult:
    # Callers may pass text ids (from a database row or JSON). Compare them as UUIDs, as search.py
    # and events.py do. A malformed id is a caller error: ValueError, not a failed index.
    video_id, organization_id, camera_id = (UUID(str(value)) for value in (video_id, organization_id, camera_id))
    try:
        if get_mode() is PackageMode.UNCONNECTED:
            raise PackageError("MODELS_NOT_CONNECTED", "model packages are not connected")
        path = Path(video_path)
        if not path.is_file():
            raise PackageError("VALIDATION_FAILED", "video file not found")
        vendor = load_vendor("index")
        # Detection, tracking and ReID run inside the index call (09-ai-adapter-contract.md §0).
        tracks.connect(vendor)

        def run() -> IndexResult:
            try:
                # The package stores ids as text; it returns None on success and raises on failure.
                raw = vendor.index_video(str(path), str(video_id), str(organization_id), str(camera_id))
            except Exception as error:
                code = _vendor_failure_code(error)
                if code is not None:
                    raise PackageError(code, "index package reported a failure")
                _LOG.exception("index package failed for video %s", video_id)
                raise
            if raw is None:
                return IndexResult(status=IndexStatus.COMPLETED, error=None, video_id=video_id)
            return IndexResult.model_validate(raw, from_attributes=True)

        return check_index_result(guarded(run), video_id)
    except PackageError as error:
        return IndexResult(status=IndexStatus.FAILED, error=error.code, video_id=video_id)
