# SHAWAF backend

This is the backend code repository. NestJS, FastAPI, workers, and the local stack are committed here. Reading material stays in the private tasks repository: [shawaf](https://github.com/Nabillco/shawaf).

`main` is the shared line. A member commits on their own branch and opens a pull request into `main`. Omar Mahmoud reviews that pull request and merges it. Nobody else merges into `main`.

## Branches

| Member | Branch | Code in this repository |
|---|---|---|
| Jana Wael | `jana` | `apps/backend` shell, login, scope, invitations, health |
| Rokayya Aly Hosny | `rokayya` | `apps/backend` Prisma schema `app`, storage, cameras, videos, clips |
| Ahmed Mahmoud Labib | `labib` | `apps/backend` HMAC client, callbacks, search, alerts |
| Omar Mahmoud | `omar` | `ai` API and workers, `deployment` |
| Ola Omara | `ola` | `ai` packages, checks, and the `analytics` migration |

Clone the repository and switch to your own branch from the table. Jana uses `jana`. Rokayya uses `rokayya`. Labib uses `labib`. Omar uses `omar`. Ola uses `ola`.

```bash
git clone https://github.com/janawaelgaber/Shawaf_Backend_repo.git
cd shawaf-backend
git checkout <your-branch>
```

Update your branch from `main`, commit, and push that same branch:

```bash
git pull origin main
git merge main
git push -u origin <your-branch>
```

Open a pull request into `main`. This example is Jana's branch. Each person uses their own branch name.

```bash
gh pr create --base main --head jana --title "SCRUM-24 login" --body "Implements the login ticket."
```

The member opens that pull request. Omar reviews it on GitHub and presses merge. A member does not merge their own pull request, except Omar when the branch is `omar`. Do not push directly to `main`, and do not force-push `main`.

The owner invites each person from **Settings → Collaborators**. Use that person's GitHub username.

## What you need while coding

The browser calls NestJS on port `4000` at `/api/v1`. NestJS calls FastAPI on port `8000` at `/internal/v1`. Python calls NestJS back at `/internal/v1`.

PostgreSQL database `shawaf` has two schemas. `shawaf_app` writes `app`. `shawaf_ai` writes `analytics`. There is no foreign key between them. Rokayya adds Prisma migrations for `app`. Ola's SCRUM-138 is the only Alembic migration for `analytics`.

Redis queues are `pipeline.gpu`, `pipeline.cpu`, `media.clips`, and `callbacks`. A processing message is `job_id` only. Object storage is the bucket `shawaf-media`.

HMAC uses `NEST_TO_AI_HMAC_SECRET` from NestJS to FastAPI and `AI_TO_NEST_HMAC_SECRET` from Python to NestJS.

Phase 1 does not wait for Phase 2. Do not add a field, table, or error code that the ticket does not name. Unspecified behavior is listed in the tasks repository at `02-Backend-Implementation-Guides/07-Open-Decisions.md`.

## Where the contracts are

| Question | Read this in `shawaf` |
|---|---|
| Your tickets | `02-Backend-Implementation-Guides/` |
| Columns | `01-API-Contract/10-database-erd.md` |
| Public JSON | `01-API-Contract/openapi/public-api.v1.yaml` |
| Internal JSON | `01-API-Contract/openapi/internal-inference-api.v1.yaml` and `internal-callbacks.v1.yaml` |
| Folders | `01-API-Contract/07-repository-layout.md` |

## Layout

```text
apps/web/         Frontend placeholder. Empty until the frontend ticket.
apps/backend/     NestJS on port 4000. Jana, Rokayya, and Labib.
ai/               FastAPI on port 8000, workers, and analytics models. Omar and Ola.
deployment/       PostgreSQL, Redis, and MinIO. Omar, SCRUM-16.
contracts/        Shared contract files. Empty placeholder for now.
scripts/          repo_tree.py checks this layout (SCRUM-120).
```

`apps/api`, `apps/ml-api`, and `apps/worker` must not exist. Check the layout with `python scripts/repo_tree.py`.

Each member fills the module named on their ticket. See the [deployment README](deployment/README.md) for Omar's completed implementation, local checks, and pending integration.

## Run it locally

Needs Docker, Python 3.11 or newer, and Node 22. All commands start from the repository root.

```bash
# 1. PostgreSQL, Redis, MinIO (SCRUM-16)
docker compose -f deployment/docker-compose.yml up -d

# 2. Env file now lives in deployment/. Copy it for Prisma.
cp deployment/.env.example apps/backend/.env          # Windows: copy deployment\.env.example apps\backend\.env
```
Follow the [local deployment instructions](deployment/README.md#start-the-stack) to set up Compose and start the stack.


NestJS, in its own terminal. It does not need the database just to boot.

```bash
cd apps/backend
npm install
npx prisma generate
npm run start:dev
```

FastAPI, in another terminal. `pyproject.toml` now lives in `ai/` (SCRUM-45, SCRUM-130).

```bash
python -m venv .venv
source .venv/bin/activate                             # Windows: .venv\Scripts\activate
cd ai
pip install -e ".[dev]"
uvicorn ai.api.main:app --port 8000
```

Python reads `AI_DATABASE_URL` from the environment. It does not load `.env` by itself, so export it before any code that opens a database session.

Rokayya adds each Prisma migration with the ticket that writes that table. Ola's SCRUM-138 is the only Alembic revision, from the repository root:

```bash
alembic -c ai/persistence/alembic.ini revision -m "SCRUM-138 analytics schema"
```

Omar does not add an Alembic revision. Phase 2 modules `src/cases` and `src/notifications` exist and are not imported.

## Check that everything works

```bash
# Containers: postgres, redis, minio running. minio-init exits after it creates the bucket.
docker compose -f deployment/docker-compose.yml ps
docker compose -f deployment/docker-compose.yml logs minio-init      # ends with "Bucket created successfully"

# Schemas app and analytics exist
docker compose -f deployment/docker-compose.yml exec postgres psql -U shawaf_local -d shawaf -c "\dn"

# Python tests, from ai/
cd ai && pytest

# Repository layout, from the root
python scripts/repo_tree.py

# Servers. A 404 JSON from NestJS on /api/v1 means it is up.
curl http://localhost:8000/docs
curl http://localhost:4000/api/v1
```

On Windows PowerShell use `curl.exe` instead of `curl`.

If PostgreSQL fails with `port is already allocated`, something else is using 5432. Stop that container or local PostgreSQL service and start the stack again.

## Work integrated so far

| Area | Included in main |
|---|---|
| Platform and authentication | NestJS shell and CI, local login, refresh, logout, and session endpoints. |
| Media and data | Prisma application models, site and camera API code, and local and MinIO storage support. |
| Inference and deployment | Docker Compose, FastAPI health endpoints, Redis-backed Celery workers and routing, private bucket setup, automatic MinIO CORS, and signed outbox delivery. |
| Backend integration | HMAC signing and verification, processing job client, callback receipt handling, live alert persistence, and scoped search persistence. |
| AI contracts | Package interfaces and manifests, vocabulary and live label routes, analytics migration, search result validation, and persistence of search calls. Failed search persistence propagates to the API. |

### Verification

The merged checkout built successfully. The integration run passed 44 Python tests, 22 NestJS and storage unit tests, and 15 Node integration tests. The database-backed Node tests used a disposable database provisioned from the Prisma schema. The Docker smoke test verified FastAPI readiness, the Redis worker, a signed vocabulary request, and the analytics migration.

### Open integration work

- A clean Prisma deployment still needs the prerequisite application migrations. Applying the current migration chain to an empty database stops at the alerts migration because the cameras table is missing. See SCRUM-19, SCRUM-22, and SCRUM-30.
- Camera and search routes still need the shared authorization scope wired to real user sessions. See SCRUM-26 and SCRUM-27.
- Full processing, clip generation, live detection, and callback retries are tracked in SCRUM-37, SCRUM-134, SCRUM-135, SCRUM-136, SCRUM-118, and SCRUM-92.
- AI packages currently run in unconnected mode. SCRUM-140 connects the vendor implementations once the AI team delivers them.

See the [deployment guide](deployment/README.md) for setup and smoke-test commands.

## Rokayya — Phase 1 Media and Data Implementation

The `rokayya` branch contains Member 2's backend media and data implementation.

### Implemented areas

| Ticket | Area | Implementation |
|---|---|---|
| SCRUM-31 | Object storage | Private `shawaf-media` bucket integration, local storage driver, object upload/head operations, signed GET URLs, and standardized object keys |
| SCRUM-32 | Video uploads and sealing | Upload creation, object verification, video persistence, idempotent sealing, and processing-job creation |
| SCRUM-36 | Video metadata and search scope | Processing callback handling, media metadata persistence, ready/failed/running states, and authorized ready-video filtering |
| SCRUM-37 | Processing dispatch | Processing job dispatch through the inference client, queued-state updates, and pending-dispatch response behavior |
| SCRUM-81 | Video playback | Camera-scoped playback authorization, ready-state validation, short-lived signed MinIO URLs, and local fixture fallback |

### Storage conventions

- Bucket: `shawaf-media`
- Bucket access: private; anonymous public access is not enabled.
- Original videos: `videos/{video_id}/original.mp4`
- Clips: `clips/{video_id}/{start}-{end}-h264_720p.mp4`

### Verification notes

The backend build and focused unit tests have passed during implementation. Live MinIO acceptance and full cross-service integration must be verified in an environment where the required services and team components are running.

See [backend implementation details](apps/backend/README.md) for service responsibilities, routes, configuration, and test commands.
