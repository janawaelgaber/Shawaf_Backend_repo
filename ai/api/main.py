"""FastAPI on port 8000. Omar owns the process. Ola owns search, vocabulary, and labels."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.concurrency import run_in_threadpool

from ai.packages.search import warm_search_encoder
from ai.api.routes import clip_jobs, health, live_streams, processing_jobs, search, vocabulary


@asynccontextmanager
async def lifespan(app: FastAPI):
    await run_in_threadpool(warm_search_encoder)
    yield


app = FastAPI(title="SHAWAF inference", lifespan=lifespan)

app.include_router(health.router)
app.include_router(clip_jobs.router)
app.include_router(live_streams.router)
app.include_router(processing_jobs.router)
app.include_router(search.router)
app.include_router(vocabulary.router)

# Phase 1 routes, all under /internal/v1. Add the handler on the owning ticket.
# POST /processing-jobs                         Omar, SCRUM-134
# POST /search                                  Ola, SCRUM-139
# GET  /vocabulary                              Ola, SCRUM-131
# GET  /live-events/labels                      Ola, SCRUM-131
# POST /clip-jobs                               Omar, SCRUM-136
# PUT  /live-streams/{cameraId}                 Omar, SCRUM-130
# DELETE /live-streams/{cameraId}               Omar, SCRUM-130
# GET  /live-streams                            Omar, SCRUM-130
# GET  /health/ready                            Omar, SCRUM-130
# GET  /processing-jobs/{jobId}                 Phase 2, SCRUM-128
# GET  /clip-jobs/{clipJobId}                   Phase 2, SCRUM-142

