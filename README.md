# SHAWAF Backend

SHAWAF lets a user search uploaded footage in natural language, open the matching moments as video clips, and receive incident alerts from live cameras. This repository contains the public API, the Python inference services, the workers and the local development stack.

**[Download Swagger UI](docs/frontend/SHAWAF-Frontend-Swagger.zip?raw=1)** · [Frontend guide](docs/frontend/README.md) · [Local deployment](deployment/README.md) · [Test results](PHASE1-INTEGRATION.md) · [Team workflow](#team-workflow)

## Phase 1 at a glance

| If you are working on… | Start here |
|---|---|
| A browser or mobile client | [Frontend guide](docs/frontend/README.md) and the 28 active operations in the Swagger ZIP |
| Accounts, permissions, media, search or alerts | [NestJS guide](apps/backend/README.md) and [source](apps/backend/src) |
| Video processing, models or live inference | [Python guide](ai/README.md) and [live worker](ai/live/worker.py) |
| Local services and migrations | [Compose configuration](deployment/docker-compose.yml) and [environment template](deployment/.env.example) |
| Reproducing the end-to-end check | [Test setup](docs/testing/README.md) and [SCRUM-99](apps/backend/test/phase1-one-run.spec.ts) |

The current build supports frontend integration. Live alerts are experimental. The detector covers **fight, fall, running and fire**. Keep crowd formation disabled. The [verification report](PHASE1-INTEGRATION.md) documents a missed fire and an extra fight alert on fire footage. The development invitation notifier does not send email.

## Start locally

Install Git and Docker with Compose v2. The commands below use PowerShell. Run the stack on a trusted development machine with a disposable database. The Compose defaults include local credentials and publish development ports.

```powershell
git clone https://github.com/janawaelgaber/Shawaf_Backend_repo.git
Set-Location Shawaf_Backend_repo
Set-Location deployment
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Choose the model mode before starting. The default is useful for authentication, API work and infrastructure checks.

| Setting in `deployment/.env` | Behavior |
|---|---|
| `PACKAGE_MODE=unconnected` | Starts without model weights. Indexing reports `MODELS_NOT_CONNECTED`. Live detection produces no alerts. |
| `PACKAGE_MODE=real` | Enables the model packages. Follow [real model setup](#real-model-setup) first. |
| `FRONTEND_ORIGIN` | Set one exact browser origin without a trailing slash. Use `http://localhost:8081` for local Swagger. Leave empty for same-origin use. |
| `MINIO_PUBLIC_ENDPOINT` | Browser-reachable storage origin used to sign playback URLs. The local default is `http://localhost:9000`. |

From `deployment`, start the stack and check the service state.

```powershell
docker compose config --quiet
docker compose up -d --build
docker compose ps -a
docker compose logs --tail=40 backend inference-api
```

Compose applies Prisma and Alembic migrations before starting the APIs. On a fresh volume, PostgreSQL initialization and model loading can take time. The one-time `minio-init` and `minio-cors` containers should exit with code 0.

```powershell
(Invoke-RestMethod "http://localhost/api/v1/health/ready").data
(Invoke-RestMethod "http://localhost:8000/internal/v1/health/ready").data
docker compose exec inference-worker-cpu celery -A ai.workers.celery_app:celery_app inspect ping
```

Expect `database` and `storage` to be up on the public check, `postgres`, `redis` and `bucket` to be up on the internal check, and a worker reply of `pong`. These checks verify service connectivity. Run the end-to-end test to verify actual model output.

For **a disposable local demo only**, run `docker compose exec backend npm run seed:local` once the API starts. Use the [demo accounts](apps/backend/README.md#local-demo-users) for the two roles. Keep real credentials out of Git. To stop the stack and keep named volumes, run `docker compose down` from `deployment`.

### Real model setup

The repository includes the package code and [pinned weight manifest](ai/packages/tools/weights.lock.json). Obtain read access to the private model store and authenticate locally. Use a Python environment with the [model dependencies](ai/README.md#real-ai-packages-scrum-140). From the repository root, download and verify the files before rebuilding.

```powershell
python -m ai.packages.tools.download_weights
python -m ai.packages.tools.download_weights --verify
$env:PACKAGE_MODE = "real"
docker compose -f deployment/docker-compose.yml up -d --build
docker compose -f deployment/docker-compose.yml ps -a
```

The shell setting applies to that PowerShell session. For a persistent choice, set the same value in `deployment/.env`. Keep the API, workers and live service in the same mode. The supplied model image uses CPU PyTorch. The optional [GPU profile](deployment/README.md#optional-gpu-worker) selects a separate queue. Hardware acceleration requires a compatible runtime and build.

## Frontend integration

1. Download the [Swagger ZIP](docs/frontend/SHAWAF-Frontend-Swagger.zip?raw=1), extract the entire directory and open `index.html` for offline documentation. The repository's HTML file is a build template.
2. For interactive requests, set `FRONTEND_ORIGIN=http://localhost:8081` before starting the backend. After changing it, run `docker compose up -d backend minio-cors` from `deployment`.
3. In the **extracted ZIP folder**, run `python -m http.server 8081 --bind 127.0.0.1`. Open [Swagger UI](http://localhost:8081) and select the local NestJS server or the proxy.
4. Call `POST /auth/login`. Paste only `data.access_token` into **Authorize**. Send cookies with browser requests. The backend sets an HttpOnly refresh cookie. Use the same hostname throughout.

The ZIP includes the active OpenAPI YAML and JSON files, a route table and examples. The [full public contract](contracts/public-api.v1.yaml) contains 85 operations. Use the **28 marked `x-phase: 1`** in this build. The other 57 are reference material. Frontend clients use the public API and signed media links. HMAC keys and internal endpoints stay on the server.

| Interface | Address | Use |
|---|---|---|
| Nginx | `http://localhost/api/v1` | Public gateway. Requests to `/internal/` through the proxy return 403. |
| NestJS | `http://localhost:4000/api/v1` | Public API for local development |
| FastAPI | `http://localhost:8000/internal/v1` | Inference service and direct local diagnostics |
| Object storage | `http://localhost:9000` | Private objects accessed with signed URLs |
| Storage console | `http://localhost:9001` | Local operator tools |

## How requests move through the system

```mermaid
flowchart LR
    UI["Frontend"] -->|Public API| N["NestJS"]
    N -->|Prisma| A[("PostgreSQL app")]
    N -->|Signed requests| F["FastAPI"]
    F --> D[("PostgreSQL analytics")]
    F -->|Publish job IDs| R[("Redis")]
    R --> W["Celery workers"]
    W --> D
    C["Camera or fixture"] --> L["Live worker"]
    L --> D
    L -->|Callback IDs| R
    W -->|Signed callbacks| N
    N --> S[("Private media bucket")]
    W --> S
    UI -->|Signed playback| S
    W --> I[("Retrieval index")]
    F --> I
```

### Upload, search and playback

1. An `org_admin` registers a camera at a site. `POST /uploads` accepts the video and metadata as a multipart request. NestJS stores the original under `videos/{video_id}/original.mp4`.
2. Seal the upload with `PUT /uploads/{uploadId}/seal` using the upload ID as `Idempotency-Key`. Reuse the key when retrying. The worker probes and indexes the video. Poll `GET /videos/{videoId}/status` through `pending_dispatch`, `queued` and `running` until `ready` or `failed`.
3. Both roles can search authorized footage. Send `POST /search` with `query_text` and `identity_reference: null`. NestJS stores the search and ranked results. Use `GET /search` for history and `GET /search/{searchId}` to reopen it.
4. An authorized `investigator` requests a moment with `POST /search-results/{resultId}/clip` and an empty JSON object. A 202 response contains `clip_job_id` and `state: "queued"`. Repeat the same POST until a 200 response contains `url` and `expires_at`. The worker uses the stored playback bounds and saves `clips/{video_id}/{start}-{end}-h264_720p.mp4`. The browser opens the signed URL as issued.

### Live cameras and alerts

An administrator configures the stream and detection rules, then starts monitoring. The independent live worker reads RTSP over TCP or a local fixture. It checks confidence, duration and cooldown per camera and label, saves an outbox record and queues delivery. NestJS validates the signed callback and stores the alert. Clients refresh `GET /alerts` and deduplicate by `alert_id`. A monitoring setting of `on` confirms configuration. Actual frame reception is runtime state.

## Service boundaries

| Component | Responsibility |
|---|---|
| [NestJS](apps/backend/src) | Authentication, organization and camera scope, uploads, search history, clips, alerts and callback receipts |
| [FastAPI](ai/api) | Internal jobs, inference, scoped retrieval and stream configuration |
| [PostgreSQL](deployment/postgres/init.sql) | `shawaf_app` owns application data in `app` via [Prisma](apps/backend/prisma). `shawaf_ai` owns internal records in `analytics` via [Alembic](ai/persistence). Cross-schema IDs have no foreign keys. |
| [Celery and Redis](ai/workers) | CPU consumes `pipeline.cpu`, `media.clips` and `callbacks`. The optional GPU worker consumes `pipeline.gpu`. Processing messages carry a job ID. Celery Beat handles scheduling. |
| [Live worker](ai/live) | Runs independently of the Celery queues with a stable `LIVE_WORKER_ID`. Frames stay in memory. |
| Storage | MinIO-compatible private bucket `shawaf-media` for videos and clips. Workers and the query service share the private retrieval index on `retrieval-data`. |

Internal requests use `NEST_TO_AI_HMAC_SECRET`. Callback delivery uses `AI_TO_NEST_HMAC_SECRET`. Keep each value consistent between its sender and verifier. See the [inference contract](contracts/internal-inference-api.v1.yaml), [callback contract](contracts/internal-callbacks.v1.yaml) and [shared schemas](contracts).

The [NestJS media guide](apps/backend/README.md) covers storage (SCRUM-31), upload and sealing (SCRUM-32), metadata and search scope (SCRUM-36), dispatch (SCRUM-37) and playback (SCRUM-81).

## Tests and known limits

The [local verification report](PHASE1-INTEGRATION.md) records **521 automated checks passed** and two real-model walkthroughs. Each walkthrough produced a ready upload, nine ranked moments and one alert during replay. These results cover an isolated local environment. Production load and a physical camera remain unverified.

| Check | Where to run | Command |
|---|---|---|
| Repository layout | Repository root | `python scripts/repo_tree.py` |
| NestJS unit tests and build | `apps/backend` | `npm ci`, `npm run prisma:generate`, `npm test`, `npm run build` |
| Python and contracts | Repository root | `python -m pip install -e "ai[dev]"`, then `python -m pytest -q ai/tests scripts` |
| End-to-end with real models | `apps/backend` | Follow the [isolated test setup](docs/testing/README.md), then `npm run test:e2e:phase1` with Node 24 |

Database-backed tests require disposable test databases. The [test setup](docs/testing/README.md) also explains how to rebuild the Swagger handoff. If the public API changes, update the contract, regenerate the ZIP and verify its route list against NestJS.

## Team workflow

| Member | Branch | Main responsibility |
|---|---|---|
| Jana Wael | `jana` | NestJS foundation, sessions, permissions, invitations and integration checks |
| Rokayya Aly Hosny | `rokayya` | Prisma, cameras, storage, video processing state and clip requests |
| Ahmed Mahmoud Labib | `labib` | Inference client, signed callbacks, search and alerts |
| Omar Mahmoud | `omar` | FastAPI, processing workers, live monitoring, deployment and merge review |
| Ola Omara | `ola` | AI packages, validation, retrieval and analytics migration |

Start from a clean working tree. Replace `<your-branch>` with your branch above. Bring in the latest integration before working, run the relevant tests and push your branch.

```bash
git fetch origin
git switch <your-branch>
git merge origin/main
# Make and test your changes.
git status --short
git add <changed-files>
git commit -m "SCRUM-<id> Describe the change"
git push -u origin HEAD
```

Open a pull request into `main` with the Jira ID, test results and any contract or migration changes. Omar reviews and merges the team's pull requests. Keep personal environment files, checkpoints, test recordings and access tokens out of commits.

Implementation guides, the ERD and open decisions live in the [team documentation repository](https://github.com/Nabillco/shawaf). The frontend team maintains its own application. `apps/web` is a layout placeholder in this checkout.
