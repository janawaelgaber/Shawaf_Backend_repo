# SHAWAF Phase 1 integration record

## Current result | 22 December 2026

**Frontend integration can start against the local build.** Treat the four-label detector as experimental. Two fire samples require review. The invitation notifier has no email transport. These results apply to the working tree based on `896528d` on `codex/phase1-integration`. They do not assert a remote deployment or a Jira status change.

- [Frontend guide](docs/frontend/README.md) and [reproduction steps](docs/testing/README.md)
- [Jana's SCRUM-99 test](apps/backend/test/phase1-one-run.spec.ts) and [live adapter tests](ai/tests/test_live_windows.py)
- [Swagger exporter](scripts/build_frontend_swagger.py) and [source contract](contracts/public-api.v1.yaml)

### Product checks

The local [SCRUM-99](https://shawaf.atlassian.net/browse/SCRUM-99) walkthrough passed twice with real inference. The second run checked the corrected queued clip receipt. Both runs printed the following report.

```json
{"upload_ready":true,"search_moments":9,"alerts":1}
```

1. A demo administrator uploaded a multipart video. Sealing it again with the same key returned the original job. The two distinct uploads produced two processing jobs, two runs and one pipeline task per upload.
2. An investigator queried the authorized video for `a person running`. Each search returned nine ranked moments for the selected video with no score in the public result. History and reopening returned saved results. This checks retrieval and persistence. Relevance was not human-scored.
3. On the final run the clip endpoint returned 21 queued receipts with the same job ID followed by 200. The signed clip and video were nonempty downloads. Removing their signatures yielded 403. The HTTP test checks bytes and permissions. It does not measure browser codec support.
4. Start and stop requests were replayed. The investigator received one new fight alert per acceptance run. Worker logs explicitly reported suppressed repeats. After the final frame-timing fix, a separate end-to-end replay through monitoring, live inference, the outbox, delivery and public alerts again yielded one fight and suppressed repeats. At the final checkpoint all 18 outbox rows across the scenarios were delivered.

The tests used isolated PostgreSQL, Redis and S3-compatible storage in Docker, with NestJS, FastAPI, Celery and the independent live worker on the Windows host. They used the real model mode and local weights. Indexing and live inference used one GPU in stages. A local H.264 RTSP source fed prerecorded footage over TCP. The physical camera, production load, hosted CI, the complete container-only model deployment and a real frontend application were outside this run. Under concurrent test load one indexing task took 334 seconds and logged an NMS time-limit warning. The first run took 109 seconds for that task. These are observations on this machine.

### Detector evidence

The streaming adapter reuses the checked event tensors and the approach from the separate Testing project without adding a runtime dependency on that folder. Six model files matched by hash. The original desktop model and the adapter gave the same final labels on these seven sample videos when evaluated with the same backend rules. Each was also replayed through the monitor and public alerts flow. New test cameras isolated the additional fire cases from previous cooldowns.

| Sample | Expected | Observed | Outcome |
|---|---|---|---|
| rlvs_v_519_38dc0d161d2e.mp4 | fight | fight | Pass, also over local RTSP |
| le2i_00032.mp4 | fall | fall | Pass |
| sphar_running_51b30e0314025bbf.mp4 | running | running | Pass |
| rlvs_nv_358_2851a286a6c0.mp4 | No alert | No alert | Pass |
| Recording 2026-12-20 190629.mp4 | fire | fire | Pass |
| Recording 2026-12-20 190454.mp4 | fire | No alert | Missed fire |
| fire.mp4 | fire | fire and fight | Extra action alert |

Five of seven selected checks matched the expected alert set. This is a functional sample, not an accuracy estimate. The two discrepancies also appeared with the reference detector. The team should review both recordings before changing model thresholds. No threshold was lowered for the tests. Crowd formation was excluded by request.

### Tests and interface corrections

| Check | Result |
|---|---|
| Python and contract suite | 382 passed, including migrated PostgreSQL and live worker tests |
| NestJS build, E2E TypeScript check | Passed |
| Jest / Vitest / Node tests | 53 / 70 / 16 passed |
| Public route inventory | All 28 Phase 1 method and path pairs matched Nest startup routes. The development sample endpoint was excluded. |
| HTTP coverage | Reached all 28 public operations across the checks. The invitation success test used an in-process inbox. A reused invitation token returned 401. |
| Response validation | 484 successful responses from the second walkthrough matched the runnable schema, including polling. Token and URL values were redacted for structural validation. Additional HTTP tests verified cookies, rejected access, scope and error shapes. |
| Swagger | Both specs validated. JSON and YAML matched. All seven local links/assets were served over HTTP. The offline and local configuration, guide example syntax and 12 archive entries were checked. No visual browser signoff. |

- The previous queued clip response lacked `clip_job_id`. The service now returns the saved job ID and queued state per the public schema. A ready response contains the signed URL and expiration.
- A configured `FRONTEND_ORIGIN` enables credentialed NestJS CORS. A preflight from another origin did not receive a matching allow-origin value.
- A first full test run caught a regression in frame-indexed predictions. Individual observation timestamps are preserved for that path. Both live inference heads still count as one decision per rolling window. A new test prevents one window confirming itself. The full automated rerun passed all 521 checks.
- The executable Swagger export accounts for the refresh cookie on logout, invalid invitation responses, nullable error fields and native NestJS errors. The original 85-operation public reference remains separate and unchanged.
- At review time the dependencies SCRUM-82 and SCRUM-140 had open Jira states despite executable code. This was a local rehearsal at Omar's request. The team retains ownership of Jira acceptance.

## Earlier five-member run (historical)

This local merge adds Ola's branch `d31e98b` to the four-member integration at `eaac7fa`. The GitHub heads at comparison were Jana `0b4e219`, Rokayya `152ad1b`, Labib `49bdbbc`, Ola `d31e98b` and Omar `690f7d5`. Omar's local snapshot `0389cf0` is included as well. The remote main branch was `690f7d5`.

### Merge decisions

- [AI guide](ai/README.md) keeps the worker setup and the model team's operating instructions and evidence.
- [Search](ai/api/routes/search.py) uses the [shared HMAC verifier](ai/api/security/hmac.py) and the checked package response. Missing signature headers return the existing 401 error. The SCRUM-49 mismatch check logged `EMBEDDING_SPACE_MISMATCH`, returned zero hits and recorded a zero count. It added no error field.
- [Live worker](ai/live/worker.py) measures duration across scored observations. The vendor can return one detection for a frame window. Treating the remaining frames as negatives used to reset duration before the next window. A [regression test](ai/tests/test_video_live.py) reproduced the missed alert and checks interruption, threshold and cooldown.
- [Deployment](deployment/README.md#real-model-mode) mounts the same private retrieval index in FastAPI and the pipeline workers. The opt-in image installs model dependencies and mounts weights read-only. Downloaded weights remain outside Git and the build context.
- [Search startup](ai/api/main.py) prepares the verified encoder in real mode. On the first attempt the cold request exceeded the NestJS deadline and returned 502. A second query worked. Loading the model during startup keeps that cost out of the request. The [startup tests](ai/tests/test_search_startup.py) cover both modes and reject unverified packages.
- Added the missing development dependency for image fixtures and made the tracking inventory use LF on Windows. The model team's files under `ai/packages/vendor/` are unchanged.

### Local evidence

| Test | Evidence |
|---|---|
| Automated checks | 373 Python and contract tests, 53 Jest, 70 Vitest and 16 Node integration tests. All 512 passed. No skipped tests. The NestJS build and Prisma client generation succeeded. |
| Contracts | All three OpenAPI files validated. Checked Compose configuration for both package modes and the optional GPU profile. |
| Fresh data | Prisma applied eight migrations. Alembic reached head with the analytics role. Both roles were denied cross-schema creation. Storage rejected unsigned object access. |
| Controlled service walkthrough | Tested credentials, current camera grants and revocation, foreign video access, upload, seal replay, failed processing, signed callbacks, saved search, signed clip playback and repeated monitoring requests. The fixture path with controlled model predictions stored one alert during cooldown. |
| Real retrieval | Verified all 31 locked weights. The offline retrieval checker passed on generated video fixtures with scoped queries and removal. The service test indexed a 35-second upload with the real tracking and NLP packages, returned nine ranked moments, reopened the saved results and downloaded a signed 8-second clip. All callbacks in the final walkthrough reached the delivered state. The temporary Windows harness restarted the processing worker between indexing and clip work to fit host memory. |
| Real live inference | Read a local fighting test video with FrameSource. The real detector and worker used the registry rules and eight-frame windows. A fight first appeared at 0.767 seconds of video and reached the duration gate at 1.835 seconds. One signed callback was delivered and one new alert was visible through NestJS. A separate no-incident control passed. These fixture tests cover wiring and timing only. |
| Compose | Built the model image during integration and built the final base image and NestJS image. The first fresh Compose start under disk load exhausted PostgreSQL health retries during initialization. With the local start grace configured, a second run from new volumes succeeded in unconnected mode. Public and internal readiness both returned 200 with all dependencies up. Nginx returned 403 on the internal route and the Celery CPU worker answered ping. The real model workflows ran on the host with disposable PostgreSQL, Redis and object storage containers. The full real-mode Compose stack remains untested. |

**Timing limits.** A first query still returned HTTP 502 during a concurrent Docker build after encoder warm-up was added. A subsequent query worked. Once builds stopped, a new API process served the first request in 2.08 seconds using the same real index, returned nine moments and delivered a signed five-second clip. This is one local measurement. The five-second client deadline remains unchanged. Retest under load before deployment. One readiness sample under heavy I/O reported the bucket down, then all dependencies came up without changing credentials or data. Wait for the readiness fields before the demo.

### Open checks and model limitations

- The [model handoff](ai/contracts/ai-integration-mismatches.md) and [saved certificates](ai/contracts/cert/) are evidence from Ola's branch. The original certification videos are not in Git. Keep these results separate from the local runs above.
- [SCRUM-55](https://shawaf.atlassian.net/browse/SCRUM-55) did not pass on either running clip. One processed window scored fire at 0.642, above 0.60. This is a false model candidate. The duration rule affects whether the worker actually sends an alert. [SCRUM-54](https://shawaf.atlassian.net/browse/SCRUM-54) passed for a close view and missed a smaller distant fire. The model team should also review the early fight prediction on a fall, the conditional action scores and clean fall footage. Retain the supplied events 2.0.0 release while the 2.1.0 fire-priority regression is open.
- [SCRUM-53](https://shawaf.atlassian.net/browse/SCRUM-53) remains Phase 1 in Jira. The handoff records a team deferral to Phase 2. Confirm scope with the owner. `crowd_formation` remains in the registry but this model cannot return it. Neither SCRUM-53 nor SCRUM-55 is a dependency of SCRUM-140 or SCRUM-99.
- [SCRUM-99](https://shawaf.atlassian.net/browse/SCRUM-99) requires a single real-stack run and `apps/backend/test/phase1-one-run.spec.ts`. At that time the test file was absent. The current run above supersedes this limitation. Hardware RTSP streaming, production load and hosted CI remain unverified.

## Previous four-member integration (historical)

The source notes, original test counts and Jira snapshot below refer to the earlier integration only. The five-member results above supersede its test counts and model availability.

## Sources and merge

The starting point was `main` at `690f7d5`. The local integration branch includes Jana `0b4e219`, Labib `49bdbbc`, Rokayya `152ad1b` and Omar's local snapshot `0389cf0` on top of remote Omar `690f7d5`. The original working copy was preserved. Ola's changes arrived in the five-member merge above. Shared interfaces and the analytics migration already on the base remain available.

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

- The earlier four-member run predated SCRUM-140. Jana's SCRUM-99 requires the actual packages and all of its dependencies. The separate walkthrough with simulated model results cannot certify SCRUM-99, model accuracy, GPU execution or a physical camera.
- SCRUM-32 and SCRUM-123 show metadata and require a completed file. The branch already transferred that file using multipart form data. The public description preserves that transport. Confirm the file field with the frontend before client handoff.
- Refresh sessions and pending invitations are still in memory. The invitation notifier is a stand-in. Restart persistence for these and external email delivery were not demonstrated.
- The migration checks used empty disposable databases. Inspect previous failed migrations or manually created tables before adopting this chain on an existing volume. Never reset a shared database to reproduce this test.
- Slow dependency timing, default shutdown behavior under long operations and hosted GitHub CI were not certified by this run. No Phase 2 implementation was required.

## Historical Jira snapshot for the original four branches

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
