from fastapi import APIRouter, Depends

from ai.api.routes.search import verify_signature
from ai.contracts.api import LiveLabelsResponse, VocabularyResponse
from ai.registry.loader import get_live_labels, get_vocabulary

router = APIRouter(
    prefix="/internal/v1",
    tags=["vocabulary"],
    dependencies=[Depends(verify_signature)],
)


@router.get("/vocabulary", response_model=VocabularyResponse)
async def get_vocabulary_route() -> VocabularyResponse:
    return get_vocabulary()


@router.get("/live-events/labels", response_model=LiveLabelsResponse)
async def get_live_event_labels_route() -> LiveLabelsResponse:
    return get_live_labels()
