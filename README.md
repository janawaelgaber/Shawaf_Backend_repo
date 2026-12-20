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
cd Shawaf_Backend_repo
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
contracts/        Shared JSON Schemas and OpenAPI documents.
scripts/          repo_tree.py checks this layout (SCRUM-120).
```

`apps/api`, `apps/ml-api`, and `apps/worker` must not exist. Check the layout with `python scripts/repo_tree.py`.

Each member fills the module named on their ticket. See the [deployment README](deployment/README.md) for Omar's completed implementation, local checks, and pending integration.

## Run it locally

Use [the deployment guide](deployment/README.md#start-the-stack) for the combined NestJS and FastAPI stack. From the repository root with Docker running, use a fresh local development database for the first check.

```powershell
Set-Location deployment
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up -d --build
docker compose ps -a
docker compose logs --tail=30 backend inference-api
```

When the APIs are listening, run these checks from `deployment`. Seed only a disposable local demo database. The demo logins are in the [NestJS guide](apps/backend/README.md#local-demo-users).

```powershell
docker compose exec backend npm run seed:local
curl.exe -i http://localhost/api/v1/health/ready
curl.exe -i http://localhost:8000/internal/v1/health/ready
curl.exe -i http://localhost/internal/v1/health/live
```

Expect the public and internal readiness checks to report healthy dependencies. The last request goes through Nginx, which blocks internal routes with HTTP 403. With `PACKAGE_MODE=unconnected`, healthy infrastructure still cannot produce real model results. Check [Phase 1 integration](PHASE1-INTEGRATION.md) for evidence and remaining dependencies.

For local development outside Docker, use Node 22 and Python 3.11 or newer. Start only the dependencies you need so the API ports are free. Install Python with `python -m pip install -e "ai[dev]"` from the root. Export `AI_DATABASE_URL` and set the Redis and storage endpoints for your host. For NestJS see [backend configuration](apps/backend/README.md). The existing Alembic migration belongs to SCRUM-138. Compose applies it to `analytics` and Prisma applies the application migrations to `app`.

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

The [integration record](PHASE1-INTEGRATION.md) separates the real storage and service checks from tests using model doubles.

See [backend implementation details](apps/backend/README.md) for service responsibilities, routes, configuration, and test commands.
