"""SCRUM-128/130. Only the live worker can change worker_id."""

from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from ai.api.security.hmac import verify_signature
from ai.api.security.signed_route import SignedRoute, error_response
from ai.contracts.packages import LiveLabel
from ai.live.status import active_keys, status_key
from ai.persistence.models import LiveCamera
from ai.persistence.session import new_session

router = APIRouter(prefix="/internal/v1/live-streams", tags=["live"],
                   dependencies=[Depends(verify_signature)], route_class=SignedRoute)


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: LiveLabel
    min_score: float = Field(ge=0, le=1)
    min_duration_ms: int = Field(ge=0)
    cooldown_s: int = Field(ge=0)


class Stream(BaseModel):
    model_config = ConfigDict(extra="forbid")
    camera_id: UUID
    config_version: int
    monitoring: Literal["on", "off"]
    mode: Literal["rtsp_pull", "push"]
    rtsp_url: str | None
    rules: list[Rule]

    @model_validator(mode="after")
    def check_stream(self):
        if self.rtsp_url is not None:
            url = urlsplit(self.rtsp_url)
            if self.mode == "push" or url.scheme not in ("rtsp", "rtsps") or not url.hostname:
                raise ValueError("Expected an RTSP camera")
        return self


class StreamRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    organization_id: UUID
    stream: Stream


def snapshot(camera):
    return {"camera_id": camera.camera_id, "config_version": camera.config_version,
            "monitoring": camera.monitoring, "worker_id": camera.worker_id}


@router.put("/{cameraId}")
def put_stream(cameraId: UUID, body: StreamRequest):
    stream = body.stream
    if cameraId != stream.camera_id:
        return error_response("VALIDATION_FAILED")
    fields = stream.model_dump(exclude={"rules", "camera_id"})
    fields["rules"] = [rule.model_dump(mode="json") for rule in stream.rules]
    with new_session() as session, session.begin():
        session.execute(insert(LiveCamera).values(
            camera_id=cameraId, organization_id=body.organization_id, **fields,
        ).on_conflict_do_nothing(index_elements=["camera_id"]))
        camera = session.get(LiveCamera, cameraId, with_for_update=True)
        if camera.organization_id != body.organization_id or stream.config_version < camera.config_version:
            return error_response("LIVE_STREAM_CONFLICT")
        if stream.config_version > camera.config_version:
            for key, value in fields.items():
                setattr(camera, key, value)
        return {"data": snapshot(camera)}


@router.delete("/{cameraId}")
def stop_stream(cameraId: UUID):
    with new_session() as session, session.begin():
        session.execute(update(LiveCamera).where(LiveCamera.camera_id == cameraId)
                        .values(monitoring="off"))
    return {"data": {"camera_id": cameraId, "monitoring": "off"}}


@router.get("")
def list_streams():
    with new_session() as session:
        cameras = session.scalars(select(LiveCamera).order_by(LiveCamera.camera_id)).all()
    active = active_keys(cameras)
    return {"data": {"items": [
        {**snapshot(camera), "open": status_key(camera) in active} for camera in cameras
    ]}}
