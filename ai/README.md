# ai

FastAPI on port 8000, prefix `/internal/v1`.

| Path | Owner |
|---|---|
| `api/`, `workers/`, `pipeline/runner.py`, `media/`, `live/` | Omar |
| `contracts/`, `registry/`, `packages/`, `persistence/`, `pipeline/validation.py`, `api/routes/search.py` | Ola |

`persistence/models.py` maps the `analytics` schema. Use the existing SCRUM-138 revision. Do not generate a second migration.

`workers/celery_app.py` declares `pipeline.gpu`, `pipeline.cpu`, `media.clips`, and `callbacks`. The live worker is not one of those queues.

`pyproject.toml` lives in this folder (SCRUM-45, SCRUM-130). It points setuptools and pytest one level up (`where = [".."]`, `pythonpath = [".."]`) so the `ai` package is found from inside `ai/`. Python 3.11 or newer.

Run these from this folder with a virtual environment active:

```bash
pip install -e ".[dev]"
pytest
uvicorn ai.api.main:app --port 8000
```

Open `http://127.0.0.1:8000/docs` to see the routes. `/` returns 404 because no route is defined there.

Alembic commands use a path from the repository root:

```bash
alembic -c ai/persistence/alembic.ini upgrade head
```

CI runs the same `pip install` and `pytest` with `working-directory: ai` in `.github/workflows/backend.yml`.

## Processing job acceptance (SCRUM-134)

NestJS signs `POST /internal/v1/processing-jobs` with the same
`NEST_TO_AI_HMAC_SECRET` that the API verifies. Configure `AI_DATABASE_URL`
for the migrated analytics database and `CELERY_BROKER_URL` for Redis.
Compose uses the service hostname `redis`. A host process uses the published port.

- A new job returns 202. Replaying it returns 200 with the original run ID and UTC acceptance time.
- The API returns `error.code` for invalid signatures (401), conflicting job identity (409) and broker failure (503). The NestJS client retries 503 only.
- A recent SCRUM-45 heartbeat advertising `pipeline.gpu` selects that queue. Otherwise the API selects `pipeline.cpu`. This checks worker availability, not GPU hardware.
- The sole argument to `pipeline.process_video` is the job ID. The worker loads the remaining inputs from PostgreSQL.

### Handoff to SCRUM-135

Use `ai.pipeline.jobs.load_job(session, job_id)` in a short database transaction.
Copy the inputs and close the transaction before downloading media. The helper waits
for an in-flight submission to commit or roll back. Never process a missing row.
PostgreSQL and Redis do not share a transaction. A lost publish confirmation or a
failed database commit after publication can leave a duplicate or orphan delivery.
The HTTP receipt deduplicates accepted requests, not all worker side effects.

### Tests

Run `python -m pytest ai/tests/test_processing_jobs.py -q` from the repository root
with the development dependencies installed. Database cases require an isolated
PostgreSQL database with the existing SCRUM-138 migration applied. Set
`SCRUM134_TEST_DATABASE_URL` to its `postgresql+psycopg://` URL. The database name
must end in `_test`. The tests only clean up their own random job IDs. They stub
publication and never migrate the configured application database.

## Worker retries (SCRUM-92)

1. Add each callback with `add_pending_callback` in its producer's transaction.
   After the transaction commits, dispatch `deliver.delay(str(outbox_id))` on
   `callbacks`. The insert alone does not schedule delivery.
2. Each attempt locks that outbox row, skips terminal rows, and signs a fresh
   POST to `backend:4000` with the original body and sequence. A 2xx receipt
   must have `accepted: true` and a boolean `duplicate` (SCRUM-93).
3. HTTP 404 and 409 or malformed stored messages end in `failed`. HTTP 401
   logs a warning. Temporary failures, timeouts and unconfirmed receipts
   leave the row `pending`. The transaction closes before Celery retries.
4. Backoff starts at 5 seconds and doubles up to 600 seconds per wait. The cap
   is a local policy to keep delayed retries below Redis visibility timeout.
   The absolute 24-hour deadline travels in a Celery message header starting
   with the first attempt. At the deadline the worker marks the row `failed`
   without another POST. Do not enqueue a new chain to retry a pending row.
   The five-column schema does not retain timing if the broker loses the chain.

The task named `pipeline.process_video` gets a separate Celery retry policy.
SCRUM-135 raises `RetryablePipelineError` from `ai.workers.celery_app`
only for a known temporary failure. A corrupt input produces the terminal
`probe` failure callback and must never raise that exception. Celery's default
retry limit applies to this pipeline policy, not to callback delivery.

From the repository root run `python -m pytest ai/tests/test_callback_retries.py -q`.
These tests isolate the retry policies from the backend and media processing.

## Video processing and clips

- **SCRUM-135** runs `pipeline.process_video(job_id)` on the selected pipeline queue. It reads the job from `analytics.jobs`, downloads the private object and checks its metadata and first frame. The first two progress messages identify probe and index. A corrupt input stops at probe. A successful probe leads to one call to `index_video`. The terminal callback carries media information on success or the failed stage and error on failure. A recorded terminal callback prevents processing that job again.
- **SCRUM-136** accepts signed `POST /internal/v1/clip-jobs`. Supply the exact playback interval in milliseconds, up to 120 seconds, and `h264_720p`. The service checks the source duration before insertion. The `media.clips` worker cuts with FFmpeg, stores the result privately and commits the final state and callback together. NestJS signs the stored object key for playback. A replay returns 200 with the ready key or 202 otherwise. Reuse an ID only for the original request. The contract leaves the response for a changed request under the same ID open.

## Live streams

- **SCRUM-86** reads RTSP over TCP and reconnects after a drop. A null URL plays [sample.mp4](../deployment/fixtures/sample.mp4), a synthetic test video. Frames stay in the worker process. Redis carries a short-lived open flag for the status endpoint.
- **SCRUM-118** runs as `python -m ai.live.worker`. Set a unique, stable `LIVE_WORKER_ID` per process and reuse it on restart. The worker can claim unassigned cameras or resume its own. A different worker cannot take over a permanently absent owner. Recovery for that case is still open.
- Send signed `PUT /internal/v1/live-streams/{cameraId}` with the organization and versioned stream settings. Use `GET /internal/v1/live-streams` for runtime status and `DELETE /internal/v1/live-streams/{cameraId}` to turn monitoring off. The worker checks score, continuous duration and cooldown per camera and label before it records an event. The callback uses the organization saved on the camera.
- For local testing only, `LIVE_SEED_FIXTURES=1` enables the two seed cameras while the migrated table is empty. Defaults use `PACKAGE_MODE=unconnected` until SCRUM-140. Expect `MODELS_NOT_CONNECTED` at index and no live detections in that mode.

### Verification

From the repository root with the development dependencies installed, run
`python -m pytest ai/tests -q`. Use a disposable migrated PostgreSQL database
and set `SCRUM134_TEST_DATABASE_URL` as described above for database tests.
The media tests exercise real file decoding and clip encoding. Test doubles
supply model outputs and capture delivery requests. Check deployment with
the [Compose instructions](../deployment/README.md) before testing with NestJS.

## Status

Done: SCRUM-20, SCRUM-131, SCRUM-137, SCRUM-138, SCRUM-139, and the label registry for SCRUM-51 to SCRUM-55.
Waiting on `ai/packages/vendor/` from the AI team: SCRUM-140 and the certification checks (SCRUM-39, SCRUM-47 to SCRUM-55).
