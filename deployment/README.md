# Local backend deployment

## Omar's changes

| Ticket | What this branch adds |
| --- | --- |
| [SCRUM-16](https://shawaf.atlassian.net/browse/SCRUM-16) | Local Compose stack for PostgreSQL, Redis, MinIO, Nginx, and FastAPI. Adds FastAPI liveness and readiness endpoints, private media bucket setup, and automatic CORS configuration when an origin is set. |
| [SCRUM-45](https://shawaf.atlassian.net/browse/SCRUM-45) | CPU and optional GPU Celery workers, Celery Beat, Redis heartbeats, late acknowledgments, and redelivery on worker loss. |
| [SCRUM-46](https://shawaf.atlassian.net/browse/SCRUM-46) | Four Redis-backed Celery queues. Video processing selects the CPU or GPU queue. Clip and callback tasks have explicit routes. |
| [SCRUM-93](https://shawaf.atlassian.net/browse/SCRUM-93) | Helpers to add a pending callback in the caller's database transaction, plus a registered Celery task that reads the outbox row, signs and sends the HTTP request, and records an accepted receipt. An HTTP 500 leaves the row pending. |

## Start the stack

From the repository root, with Docker running:

```powershell
cd deployment
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up -d --build
docker compose ps -a
```

| Service | What the tickets name |
|---|---|
| PostgreSQL `shawaf` | Schema `app` for `shawaf_app`. Schema `analytics` for `shawaf_ai`. |
| Redis | Queues `pipeline.gpu`, `pipeline.cpu`, `media.clips`, `callbacks`. |
| MinIO (`pgsty/silo` image) | Bucket `shawaf-media` on port 9000. Console on 9001. |
| `minio-init` | Runs once, creates the bucket, then exits. This is normal. |

`shawaf_local` is only the local superuser that creates the two application users. Application code does not use it. RabbitMQ is not part of this stack. NestJS runs at `backend:4000` and FastAPI runs at `inference-api:8000`. The local containers apply pending migrations with their respective database roles before starting the APIs. Run `docker compose exec backend npm run seed:local` only in a disposable demo environment. If an older database has tables created outside migrations or failed migrations, inspect and reconcile its history before using it. Preserve existing volumes.

## Real model mode

The default `unconnected` mode keeps the model dependencies optional. It cannot
produce real search hits or live detections. Follow the [model setup](../ai/README.md#real-ai-packages-scrum-140)
to install the Python tools and obtain read access to the pinned weights.
From the repository root in PowerShell, with the Python environment active, run

```powershell
python -m ai.packages.tools.download_weights
python -m ai.packages.tools.download_weights --verify
```

Resolve any failed verification before continuing. Keep weights on the host.
During a local cold start under disk load, new PostgreSQL storage took over
three minutes to initialize and loading the text encoder took over seven.
The local Compose setting `LOCAL_START_PERIOD` gives both health checks a
ten-minute grace period. Docker accepts a successful probe immediately.
Tune it to the host. API deadlines and task retry settings stay unchanged.

```powershell
$env:PACKAGE_MODE = "real"
docker compose -f deployment/docker-compose.yml up -d --build
docker compose -f deployment/docker-compose.yml ps -a
docker compose -f deployment/docker-compose.yml logs --tail=30 inference-api
```

Wait for `inference-api` to become healthy before uploading or searching. It loads
the text encoder before serving the first request and stops on missing or invalid
search weights in real mode. The image installs CPU PyTorch. The GPU profile
routes tasks to a separate queue and requires an appropriate runtime and build
to execute on GPU hardware.

The API, pipeline workers and live worker mount the vendor directory read-only.
The API and pipeline workers share the package's private SQLite index in
`retrieval-data`. Preserve this volume together with the database and media.
PostgreSQL still owns the application history and analytics records.
To switch back, set `$env:PACKAGE_MODE = "unconnected"` and rerun the Compose build. Keep all model services in the
same mode. See the [integration report](../PHASE1-INTEGRATION.md) for model limits.

## Environment file

Compose reads `deployment/.env` when started from this directory. From the repository root, create it only if absent.

```powershell
if (-not (Test-Path deployment/.env)) { Copy-Item deployment/.env.example deployment/.env }
```

For a standalone NestJS process, follow the [backend setup](../apps/backend/README.md). Keep both local environment files out of Git. The tracked template is `deployment/.env.example`.

## Check it

```bash
docker compose -f deployment/docker-compose.yml up -d
docker compose -f deployment/docker-compose.yml ps
docker compose -f deployment/docker-compose.yml logs minio-init
docker compose -f deployment/docker-compose.yml exec postgres psql -U shawaf_local -d shawaf -c "\dn"
```

Expected: `postgres`, `redis`, `minio` running, `Bucket created successfully local/shawaf-media` in the `minio-init` log, and schemas `app` and `analytics` listed.

Reset everything, including data:

```bash
docker compose -f deployment/docker-compose.yml down -v
```

## Common problem

`Bind for 0.0.0.0:5432 failed: port is already allocated` means another PostgreSQL is running on the host or in another container. Stop it, or on Windows run `Stop-Service postgresql-x64-<version>` in an Administrator PowerShell. Find the owner with `netstat -ano | findstr :5432`.
After changing the Python code or dependencies, rebuild the services that use the Python image:

```powershell
docker compose up -d --build inference-api inference-worker-cpu inference-beat
```

| Service | Role |
| --- | --- |
| `postgres` | Database `shawaf`. NestJS uses schema `app` with `shawaf_app`. FastAPI uses schema `analytics` with `shawaf_ai`. The local bootstrap account is `shawaf_local`. |
| `redis` | Celery broker on the Compose network at `redis://redis:6379/0`. |
| `minio`, `minio-init`, `minio-cors` | Object storage on port 9000 and setup for the private `shawaf-media` bucket. The two setup containers exit when their work finishes. |
| `inference-api` | FastAPI on host port 8000 for direct local testing. |
| `inference-worker-cpu` | Celery worker for `pipeline.cpu`, `media.clips`, and `callbacks`. |
| `inference-live` | Independent camera worker for SCRUM-86 and SCRUM-118. |
| `inference-beat` | Celery scheduler. |
| `proxy` | Nginx on host port 80. Requests under `/internal/` return HTTP 403 through the proxy. |

PostgreSQL and MinIO use named volumes to preserve local data across container restarts. Nginx forwards `/api/` to `backend:4000` and rejects `/internal/` on its public port.

## Verify the stack

Run these commands from `deployment`:

```powershell
(Invoke-RestMethod "http://localhost:8000/internal/v1/health/ready").data
curl.exe -i http://localhost/internal/v1/health/live
docker compose logs --tail=50 inference-worker-cpu inference-beat
docker compose exec inference-worker-cpu celery -A ai.workers.celery_app:celery_app inspect ping
```

With the dependencies ready, the first command reports `postgres`, `redis`, and `bucket` as `up`. The proxy request returns `403 Forbidden`. The CPU worker logs show `ready` after connecting to Redis, and `inspect ping` returns `pong`.

## Optional GPU worker

```powershell
docker compose --profile gpu up -d --build inference-worker-gpu
docker compose logs --tail=35 inference-worker-gpu
docker compose --profile gpu stop inference-worker-gpu
```

The GPU worker listens on `pipeline.gpu` with concurrency set to 1. This startup check verifies the worker's Redis connection and queue subscription. Running GPU workloads also requires GPU access inside the container and task code that uses it.

## Browser upload CORS

Set `FRONTEND_ORIGIN` in `deployment/.env` to the approved frontend origin (scheme, host, and port if applicable). Leave it empty until an origin is assigned. An empty value makes the setup script skip changes to the bucket, including any rule already stored there.

On startup, Compose runs `minio-cors` after bucket creation succeeds. Check the result with `docker compose logs minio-cors`. A configured origin enables the browser upload rule. An empty origin skips configuration.

## Video, clips and live monitoring

The live worker waits for the FastAPI process, which applies the existing SCRUM-138 migration. See [AI setup and tests](../ai/README.md).
From the deployment directory, with the storage services initialized, run

```powershell
docker compose up -d --build inference-api inference-worker-cpu inference-live
docker compose ps inference-api inference-worker-cpu inference-live
docker compose logs --tail=40 inference-live inference-worker-cpu
```

Keep `LIVE_WORKER_ID` stable for each process. Use `LIVE_SEED_FIXTURES=1` only
for a local demo with an empty camera table. The sample video is bundled in
the image. With `PACKAGE_MODE=unconnected` a live stream can open without
generating alerts. The CPU worker delivers signed callbacks to `backend:4000`
on the Compose network. Set both directional HMAC secrets to match NestJS.

## Callback delivery

The CPU worker consumes `callbacks.deliver` with an outbox UUID and posts the stored body to `backend:4000`. Its local defaults use the analytics database role and the example signing secret. Set `AI_TO_NEST_HMAC_SECRET` to the same value as the NestJS verifier for integration. The Compose database hostname is `postgres`.

## Verification and integration

- Verified locally that FastAPI reports its dependencies up, the proxy returns HTTP 403 on internal routes, and PostgreSQL roles can access their assigned schemas. Checked volume persistence and anonymous MinIO access.
- Verified Celery queue assignments, heartbeat updates, and redelivery after worker loss. The in-flight shutdown test used a 45-second grace period.
- Verified callback insert commit and rollback against a disposable PostgreSQL database. Tested signed delivery through Redis and Celery to an HTTP stub. An accepted receipt saved `delivered`, and an HTTP 500 preserved `pending`.
- Tested automatic CORS setup against a fresh bucket. The configured origin's preflight succeeded and an unrelated origin received HTTP 403.
- For the checks on the combined stack see the [integration record](../PHASE1-INTEGRATION.md). See the [SCRUM-92 retry policy and tests](../ai/README.md#worker-retries-scrum-92).
- Verify the one-second readiness budget under slow dependencies and the default Compose shutdown grace period with an in-flight task.

## Browser access and live test video

Set `FRONTEND_ORIGIN` to the exact origin serving the browser client and recreate the backend service. NestJS enables credentialed cross-origin requests for that origin. Without this value, use same-origin access. Bucket CORS is configured separately. For local Swagger use `http://localhost:8081` and the localhost API server.

The live worker accepts a server-controlled fixture for a null RTSP URL. See the [fixture and one-run instructions](../docs/testing/README.md) and the [frontend guide](../docs/frontend/README.md).
