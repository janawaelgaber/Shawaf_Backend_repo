"""Lazy imports keep video decoding out of the search process."""
from .errors import SpaceMismatch


def index_video(video_path, video_id, organization_id, camera_id):
    from .video import build
    from .store import replace
    rows = build(video_path)
    replace(video_id, organization_id, camera_id, rows)


def search(query_text, authorized_video_ids, identity_reference, include_tentative, limit):
    from .store import rank
    if identity_reference is not None or include_tentative is not True:
        raise ValueError("Unsupported Phase 1 search options")
    return rank(query_text, authorized_video_ids, limit, include_tentative)


def forget_video(video_id):
    from .store import forget
    forget(video_id)
