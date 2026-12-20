# SHAWAF Phase 1 integration record

**Local verification passed for the paths below. Real model acceptance is pending.** Keep this branch local until the remaining package work is available. No Jira changes are needed to reproduce these results.

## Sources and merge

The starting point was `main` at `690f7d5`. The local integration branch includes Jana `0b4e219`, Labib `49bdbbc`, Rokayya `152ad1b` and Omar's local snapshot `0389cf0` on top of remote Omar `690f7d5`. The original working copy was preserved. No new commits were fetched or merged from Ola's branch. Shared interfaces and the analytics migration already on the base remain available.

Two files needed conflict resolution. [The backend guide](apps/backend/README.md) retains the authentication and media sections. [SearchModule](apps/backend/src/search/search.module.ts) keeps saved search and imports the shared video scope through VideosModule.

The review covered 54 Phase 1 issues including 9 umbrella items across these four assignees from a 140-issue board snapshot. The table at the end records the Jira statuses at review time. A status is independent of whether a path was exercised. Responsibilities below identify component ownership. Several problems appeared only when the components were connected.

## What changed and why

| Area | Evidence and correction |
|---|---|
| Jana, SCRUM-24, 26, 27, 29, 121 | Switched runtime accounts and camera grants from stand-ins to Prisma. Connected the token, permissions and current organization scope to controllers. The isolation test now uses the real camera controller with test providers. Added the public health probes and packaged NestJS for Compose. |
| Rokayya, SCRUM-19, 22, 30, 32, 37 | Empty PostgreSQL failed at the alerts migration with P3018 because app.cameras was missing. Added the seven foundation tables from existing Prisma models and a migration for the model's upload timestamp. Aligned the existing index, added an explicit demo seed, protected seal replays and prevented dispatch or late progress from regressing terminal video states. |
| Rokayya and Jana, SCRUM-26, 81, 82, 123 | Added scoped video status and the playback data envelope. Check ownership before enforcing videos.play for both original playback and clips. The current permission map gives this to investigator. An inaccessible resource returns 404. Missing playback permission for an accessible resource returns 403. Signed URLs use the browser-facing MinIO host. |
| Labib, SCRUM-69, 77, 117, 133 | Read saved moments by search ID and current organization and camera scope. Updated callback and search integration tests to exercise signed access and connected services. |
| Rokayya and Labib, SCRUM-119, 122, 128, 86 | Connected stream, rules and monitoring changes to the signed internal live-stream PUT. Checked repeated start and stop and the version on the analytics side. |
| Omar, SCRUM-16, 45, 93 | Made readiness endpoints and callback host configurable across test and Compose networks. Wired startup of the existing analytics migration before the live process. Corrected the proxy upload limit after reproducing HTTP 413 with the SCRUM-32 example size. The 1 GiB proxy ceiling applies to the entire multipart request on the upload route. |
| Shared public contract, SCRUM-121, 122, 123 | Updated stale auth, invitation, camera, health, upload and status definitions and marked the 28 Phase 1 operations in [public OpenAPI](contracts/public-api.v1.yaml). Retained other reference operations outside this build. |

## Verification evidence

| Check | Result |
|---|---|
| NestJS build and Docker builds | Successful for the API services. The Python services shared the same image during the isolated Compose run. |
| Jest and Vitest | 53 and 70 passed respectively, including the real camera guard, public health, terminal-state and playback permission checks. |
| Node integration | 16 passed with the disposable database configured, zero skipped. |
| Python and contract suites | 121 passed with one Starlette test-client deprecation warning. The combined automated total is 260, counting each test once. |
| Contract validation | Validated the public, internal inference and callback OpenAPI documents. All 28 marked public method/path pairs matched the running NestJS router. The extra sample file route is for local fixtures. This comparison covers route presence. It does not exercise every response variant. |
| Fresh PostgreSQL | Eight Prisma migrations applied successfully. Prisma reported the database up to date. The analytics migration ran under the AI role. Each runtime role lacked CREATE on the other schema. |
| Isolated Docker Compose | Used temporary loopback ports and a CPU worker with concurrency two. Public and internal readiness returned 200. Nginx blocked internal access with 403. Uploaded 18,432,000 bytes through the proxy twice. With the real unconnected package setting, each job recorded MODELS_NOT_CONNECTED. All six progress and failure callbacks reached delivered. A repeated seal returned the same job. |
| Local integration with model doubles | Real APIs, PostgreSQL, Redis, Celery, object storage, video probing, clip cutting and signed callbacks. Tested wrong login, permissions, grant changes using the same token, invalid media, disconnected models and successful indexing with a simulated model response. The successful path returned ranked moments without score, reopened saved results, downloaded a signed original and a 6.3-second clip, and rejected anonymous reads. Revoking grants hid saved results. Fixture detections within cooldown persisted one alert. |

For startup and local checks use [deployment](deployment/README.md). For tests use a disposable database with both schemas, set `SCRUM133_TEST_DATABASE_URL` for the application tests and `SCRUM134_TEST_DATABASE_URL` for analytics. Run `npm run build`, `npm test` and `node --test test/*.test.cjs` from `apps/backend`. Run `python -m pytest ai/tests scripts` from the root with the Python development dependencies installed. The host walkthrough used a separate local harness outside the repository.

## Remaining boundaries

- SCRUM-140 and the real AI package integration are outside this merge. Jana's SCRUM-99 requires the actual packages and all of its dependencies. The separate walkthrough with simulated model results cannot certify SCRUM-99, model accuracy, GPU execution or a physical camera.
- SCRUM-32 and SCRUM-123 show metadata and require a completed file. The branch already transferred that file using multipart form data. The public description preserves that transport. Confirm the file field with the frontend before client handoff.
- Refresh sessions and pending invitations are still in memory. The invitation notifier is a stand-in. Restart persistence for these and external email delivery were not demonstrated.
- The migration checks used empty disposable databases. Inspect previous failed migrations or manually created tables before adopting this chain on an existing volume. Never reset a shared database to reproduce this test.
- Slow dependency timing, default shutdown behavior under long operations and hosted GitHub CI were not certified by this run. No Phase 2 implementation was required.

## Jira snapshot

### Jana Wael

| Jira | Scope | Status |
|---|---|---|
| SCRUM-5 | Backend Foundation and Contracts | To Do |
| SCRUM-6 | Multitenancy Authentication and Authorization | To Do |
| SCRUM-14 | Reliability Operations and Quality | To Do |
| SCRUM-15 | Scaffold the SHAWAF monorepo structure | Done |
| SCRUM-21 | Configure CI checks for NestJS | Done |
| SCRUM-24 | Implement local account authentication and refresh sessions | Done |
| SCRUM-26 | Implement roles and permission grants | Done |
| SCRUM-27 | Limit each request to the caller's cameras | Done |
| SCRUM-29 | Test tenant isolation and authorization boundaries | Done |
| SCRUM-99 | Test one upload, one search, and one live alert | To Do |
| SCRUM-116 | Implement organization invitations and individual account membership rules | Done |
| SCRUM-121 | Define Auth Organization Subscription Admin and Audit API contracts | Done |

### Rokayya Aly Hosny

| Jira | Scope | Status |
|---|---|---|
| SCRUM-7 | Camera Media and Ingestion Management | To Do |
| SCRUM-19 | Establish PostgreSQL migration tooling and conventions | Done |
| SCRUM-22 | Create tenant and membership database schemas | Done |
| SCRUM-30 | Implement site, camera, and topology APIs | Done |
| SCRUM-31 | Configure MinIO buckets and tenant-safe object keys | Done |
| SCRUM-32 | Upload one finished video and seal it into one job | Done |
| SCRUM-36 | Store probe metadata and resolve the caller's ready videos | Done |
| SCRUM-37 | Create one processing job and hand it to the signed client | Done |
| SCRUM-81 | Implement authorized signed playback URLs | Done |
| SCRUM-82 | Request the search-moment clip and return its signed URL | In Progress |
| SCRUM-119 | Implement camera stream detection rules and monitoring APIs | To Do |
| SCRUM-122 | Define Sites Cameras Streams Detection Rules and Live View API contracts | To Do |
| SCRUM-123 | Define Progressive Upload Video Ingestion and Processing API contracts | To Do |

### Omar Mahmoud

| Jira | Scope | Status |
|---|---|---|
| SCRUM-8 | Tracking stays inside the index package | To Do |
| SCRUM-9 | Worker runtime and the index call | To Do |
| SCRUM-13 | Live Streams and Alerting | To Do |
| SCRUM-16 | Configure the local Docker Compose environment | Done |
| SCRUM-45 | Implement CPU and GPU worker runtime management | Done |
| SCRUM-46 | Configure the four Celery queues on Redis | Done |
| SCRUM-86 | Open the camera or a fixture for the live worker | Done |
| SCRUM-92 | Retry Celery tasks and callback delivery from the outbox | Done |
| SCRUM-93 | Write callback rows to the analytics outbox | Done |
| SCRUM-118 | Build the live worker that calls detect_events and sends one alert | Done |
| SCRUM-130 | Define FastAPI Pipeline Live Worker Callback and Folder contracts | Done |
| SCRUM-134 | Accept a signed processing job onto the Redis queue | Done |
| SCRUM-135 | Probe the video, call index_video once, and send one callback | Done |
| SCRUM-136 | Cut the search-moment clip and report it ready | Done |

### Ahmed Mahmoud Labib

| Jira | Scope | Status |
|---|---|---|
| SCRUM-11 | Query Parsing and Search Orchestration | To Do |
| SCRUM-12 | Cases Privacy Audit and Exports | To Do |
| SCRUM-17 | Create the shared JSON Schema contract package | Done |
| SCRUM-18 | Generate TypeScript and Python clients from contracts | Done |
| SCRUM-28 | Add signed internal service authentication | Done |
| SCRUM-69 | Search through Ola and save the moments without a score | Done |
| SCRUM-77 | Save the search text and moments so they can be opened again | Done |
| SCRUM-90 | Store one live alert and ignore a repeated external event id | Done |
| SCRUM-117 | Receive live-event and clip callbacks | Done |
| SCRUM-124 | Define Search Retrieval Results Playback and Feedback API contracts | Done |
| SCRUM-126 | Define the one-alert contract | Done |
| SCRUM-128 | Define NestJS to FastAPI Processing Search Clip and Live Control API contracts | Done |
| SCRUM-129 | Define the callback bodies Omar sends | Done |
| SCRUM-132 | Sign and submit the processing job to FastAPI | Done |
| SCRUM-133 | Apply processing callbacks and mark the video ready or failed | Done |
