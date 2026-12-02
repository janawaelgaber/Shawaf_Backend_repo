from pathlib import Path
from uuid import UUID

from ai.contracts.errors import PackageError
from ai.contracts.packages import IndexResult, IndexStatus, PackageMode
from ai.pipeline.validation import check_index_result, get_mode, guarded, load_vendor


def index_video(video_path: str, video_id: UUID, organization_id: UUID, camera_id: UUID) -> IndexResult:
    try:
        if get_mode() is PackageMode.UNCONNECTED:
            raise PackageError("MODELS_NOT_CONNECTED", "model packages are not connected")
        path = Path(video_path)
        if not path.is_file():
            raise PackageError("VALIDATION_FAILED", "video file not found")
        vendor = load_vendor("index")

        def run() -> IndexResult:
            raw = vendor.index_video(str(path), video_id, organization_id, camera_id)
            return IndexResult.model_validate(raw, from_attributes=True)

        return check_index_result(guarded(run), video_id)
    except PackageError as error:
        return IndexResult(status=IndexStatus.FAILED, error=error.code, video_id=video_id)
