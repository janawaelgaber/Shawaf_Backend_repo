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
- For local testing only, `LIVE_SEED_FIXTURES=1` enables the two seed cameras while the migrated table is empty. The default local build uses `PACKAGE_MODE=unconnected`. See [real model mode](../deployment/README.md#real-model-mode) for the opt-in build. Expect `MODELS_NOT_CONNECTED` at index and no live detections in that mode.

### Verification

From the repository root with the development dependencies installed, run
`python -m pytest ai/tests -q`. Use a disposable migrated PostgreSQL database
and set `SCRUM134_TEST_DATABASE_URL` as described above for database tests.
The media tests exercise real file decoding and clip encoding. Test doubles
supply model outputs and capture delivery requests. Check deployment with
the [Compose instructions](../deployment/README.md) before testing with NestJS.

## Real AI packages (SCRUM-140)

The AI team's code is vendored unchanged in `packages/vendor/` (`events`, `nlp`, `detection`, `tracking`). `packages/index.py`, `search.py` and `events.py` are the only switch to it, and `packages/tracks.py` runs detection, tracking and ReID inside `index_video`. Differences from the contract: [`contracts/ai-integration-mismatches.md`](contracts/ai-integration-mismatches.md).

Real mode needs the `models` extra (Python 3.12, CPU torch shown) and the weights, which are never committed:

```bash
pip install --extra-index-url https://download.pytorch.org/whl/cpu -e ".[dev,models]"
cd .. && python -m ai.packages.tools.download_weights          # needs read access to SHAWAFF/shawaf-backend
python -m ai.packages.tools.download_weights --verify          # SHA-256 of every installed file
PACKAGE_MODE=real python -m ai.contracts.check_retrieval
python -m ai.contracts.check_index_models CLIP --out-dir ai/contracts/cert                          # SCRUM-39, 47-50
PACKAGE_MODE=real python -m ai.contracts.check_events CLIP --expect fight --out ai/contracts/cert/scrum-51-fight.json
```

`check_events` passes when the expected label is at or above its registry `min_score`, as the live worker applies it. The saved detections stay raw. `--max-side 640` shrinks large clips (4K) as they are read, and `--crop X,Y,W,H` removes black bars first. The run block records both. `--diagnose` also records what the action model and the fire model each said, because the package returns at most one detection per window.

`ai/packages/tools/weights.lock.json` pins every file and its hash at one Hugging Face revision. `--from-local DIR` installs from files already on disk, after the same hash check.

At load time, the events and NLP packages are checked through their manifests. Detection and tracking have no manifest, so `ai/packages/tracks.artifacts.json` pins every one of their files, code and weights, by SHA-256. `tracks.py` checks it before each index call, and any difference fails the index with `PIPELINE_UNAVAILABLE`. When the AI team hands over new detection or tracking files, regenerate that list with both weights installed:

```bash
python -m ai.packages.tools.make_tracks_inventory           # rewrite tracks.artifacts.json (refuses if a weight is missing or not the locked one)
python -m ai.packages.tools.make_tracks_inventory --check   # compare only, change nothing; exit 1 on any difference
```

`ai/tests/test_scrum_140_connect.py` fails until the list, the files and `weights.lock.json` agree.

## Status

Done: SCRUM-20, SCRUM-131, SCRUM-137, SCRUM-138, SCRUM-139, and SCRUM-140 (the AI team's packages are connected with `PACKAGE_MODE=real`).

Certification, real mode on CPU, outputs in [`contracts/cert/`](contracts/cert/):

The events package in use is **2.0.0** (`315349b`). 2.1.0 (`a45fe32`) was tried and reverted, because its fire priority breaks SCRUM-51 (item 29). Its results are kept as the record (`*-v2.1*.json`). `ai/packages/events.py` accepts both package answers, so moving to a fixed 2.1.x is a file swap (vendor files and manifest).

- Passed on 2.0.0: SCRUM-39, SCRUM-47, SCRUM-48, SCRUM-49, SCRUM-50, SCRUM-51 (confirmed again after the revert: `scrum-51-fight-v2.0-recheck.json`), SCRUM-52 (frames 30–89, which contain the fall: `scrum-52-fall-30-89.json`; the first cert, `scrum-52-fall.json`, uses frames 64–123, which start after the fall, when she is already on the floor), SCRUM-54 (on the second fire clip; the first clip failed, see item 24).
- Not passed: SCRUM-55. Two running clips, four windows: no `running` detection, and one window returns a false `fire` above threshold, on both 2.0.0 and 2.1.0 (item 25).
- On 2.1.0, SCRUM-51 fails: the fight clip returns `fire` (item 29). Fix needed from the AI team before upgrading.
- SCRUM-53 is marked Phase 1 in Jira. The model handoff records a deferral to Phase 2. Confirm the scope with the team. The registry accepts `crowd_formation` but the shipped model cannot emit it (item 1).
- Phase 2, not started: SCRUM-101.

Item numbers refer to [`contracts/ai-integration-mismatches.md`](contracts/ai-integration-mismatches.md).

## Live stream adapter

The [standalone worker](live/worker.py) uses [rolling windows](live/windows.py) and [the two inference heads](packages/event_stream.py) from the verified events 2.0.0 bundle. The desktop Testing directory is not required at runtime. Keep the version check and revalidate both heads before upgrading the events package. See [local verification](../docs/testing/README.md) for the real fixture and RTSP paths.
