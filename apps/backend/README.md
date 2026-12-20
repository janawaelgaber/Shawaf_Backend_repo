# apps/backend

NestJS on port 4000. Public prefix `/api/v1`. Callbacks stay on `/internal/v1`.

| Path | Owner |
|---|---|
| `src/auth`, `src/users`, `src/organizations`, `src/health`, `src/common/auth`, `src/config` | Jana |
| `prisma/`, `src/storage`, `src/cameras`, `src/videos`, `src/clips` | Rokayya |
| `src/common/hmac`, `src/inference-client`, `src/internal-callbacks`, `src/search`, `src/alerts` | Labib |
| `src/cases`, `src/notifications` | Phase 2. Not imported. |

For the combined stack use the [deployment guide](../../deployment/README.md). For host development configure `DATABASE_URL` to point at a local development database with schema `app`. Stop the Compose backend before using the same port. From `apps/backend` run

```bash
npm ci
npm run prisma:generate
npx prisma migrate deploy
npm run build
npm run start:dev
```

## Auth (SCRUM-24)

Local login, refresh sessions, logout, and `me`, under `/api/v1/auth`.

| Route | Result |
|---|---|
| `POST /auth/login` | `200 { data }` and an httpOnly `refresh_token` cookie |
| `POST /auth/refresh` | `200 { data }` with a new access token and a rotated cookie |
| `POST /auth/logout` | `204`, the refresh cookie stops working |
| `GET /auth/me` | `200 { data }` for the Bearer access token |

Errors: `INVALID_CREDENTIALS`, `ACCOUNT_DISABLED`, `RATE_LIMITED`, `VALIDATION_FAILED`.
Reusing an old refresh token revokes the whole token family.

### Local demo users

| Email | Role |
|---|---|
| `admin@demo.local` | `org_admin` |
| `investigator@demo.local` | `investigator` |

Password for both: `Passw0rd!dev`. Run `npm run seed:local` after building and migrating a disposable local database. The API queries PostgreSQL for users, memberships and organizations. Seed repositories are test doubles.

### Configuration

`JWT_SECRET` (see `deployment/.env.example`). Access token lifetime is 900 seconds and the refresh cookie lasts 7 days (`src/config/config.ts`).

Refresh sessions are kept in memory for now, so they reset when the server restarts.

## CI (SCRUM-21)

`.github/workflows/backend.yml` runs on pull requests that touch `apps/backend`, `contracts`, or the workflow file: install, Prisma generate, unit test, build, and the OpenAPI drift check. The drift check runs `npm run openapi:drift` once that script exists. The Python workflow is `ai.yml` and is not part of this file.

## Tests

`npm test` runs Jest and Vitest. After a build, `node --test test/*.test.cjs` runs the Node integration suites. Set `SCRUM133_TEST_DATABASE_URL` only for a migrated disposable database.

## Roles and permissions (SCRUM-26)

`src/common/auth/permissions.ts` maps a role to its permissions. `org_admin`: `cameras.manage`, `invitations.create`, `videos.upload`, `search.run`. `investigator`: `search.run`, `videos.play`. `auditor` and `platform_admin` are defined for Phase 2 and have none yet.

The original video and clip URLs require `videos.play`. Each service checks camera access before checking this permission so foreign IDs return 404.

Protect a route with `@UseGuards(AccessTokenGuard, PermissionsGuard)` and `@RequirePermission(...)`. A missing permission returns 403. A foreign id still returns 404 from the scope check.

## Camera scope (SCRUM-27)

`CameraScopeService.resolveCameraIds(session)` returns `{ organization_id, camera_ids }`. `org_admin` gets every camera in the organization. `investigator` gets the granted cameras that belong to the organization. It reads on every call, so a grant change applies on the next request. The Prisma scope repository reads `app.cameras` and `app.camera_grants`. Use `@ScopedRoute()` to authenticate a request and resolve its scope.

## Invitations (SCRUM-116)

`src/organizations/`. Routes under `/api/v1`: `POST|GET /organizations/{organizationId}/invitations`, `POST .../{invitationId}/revoke`, `POST .../{invitationId}/resend`, and `POST /auth/invitations/accept`. The four organization routes need the `invitations.create` permission (`org_admin`). An individual organization gets 403 `INVITE_NOT_ALLOWED`. The token is stored as a SHA-256 hash and expires after 7 days. It works once. The member cap is fixed (`MEMBER_CAP`); plan limits are SCRUM-113.

No email is sent yet. `InvitationNotifier` receives the plain token and the stand-in does nothing, so the token is never returned by the API. Invitations are kept in memory (`InMemoryInvitationRepository`); replace it with a table behind the same methods.

`OrganizationsService.removeMember` refuses to remove the last `org_admin`. No route calls it yet.

## Isolation test (SCRUM-29)

`test/isolation.spec.ts` uses two seed organizations. A foreign camera id returns 404 on a camera route and in `resolveSearchScope`; the caller's own camera is allowed for `org_admin`. The test exercises the real controller and guards with in-memory repositories and a permissive camera service. It needs no Redis, broker, or vector store.
---

# Member 2 — Media and Data Implementation

This section documents the Phase 1 media and data work owned by Rokayya.

## Storage service — SCRUM-31

Implementation: `src/storage/`

The storage module provides a common interface for local development storage and MinIO-backed object storage.

| Method | Responsibility |
|---|---|
| `putObject` | Store an object and its content metadata |
| `headObject` | Check object existence and retrieve size/content type metadata |
| `signedGetUrl` | Generate a time-limited signed GET URL when using MinIO |

The storage service also provides standardized object-key helpers.

| Object | Key pattern |
|---|---|
| Original video | `videos/{video_id}/original.mp4` |
| Clip | `clips/{video_id}/{start}-{end}-h264_720p.mp4` |

### Bucket configuration

- Bucket name: `shawaf-media`
- Public access: disabled
- Anonymous object access: must fail
- The MinIO driver initializes the bucket when required.
- The local driver stores objects under the configured local storage directory and uses the same key structure.

### Storage environment variables

| Variable | Purpose |
|---|---|
| `STORAGE_DRIVER` | Selects `local` or `minio` |
| `STORAGE_LOCAL_DIR` | Local storage directory |
| `MINIO_ENDPOINT` | MinIO endpoint |
| `MINIO_ACCESS_KEY` | MinIO access key |
| `MINIO_SECRET_KEY` | MinIO secret key |
| `MINIO_BUCKET` | Bucket name; defaults to `shawaf-media` |
| `MINIO_REGION` | S3-compatible region |
| `PUBLIC_API_BASE_URL` | Base URL used by the local playback fixture fallback |

Keep real credentials in local environment configuration. Never commit secrets.

## Video upload and sealing — SCRUM-32

Implementation:
- `src/videos/uploads.controller.ts`
- `src/videos/uploads.service.ts`

### Create an upload

`POST /api/v1/uploads`

The request includes:

- `camera_id`
- `filename`
- `content_type`
- `expected_size_bytes`
- `recorded_start_utc` (nullable)

The response contains `upload_id` and `video_id`.

### Seal an upload

`PUT /api/v1/uploads/{uploadId}/seal`

The request uses an `Idempotency-Key` header and an empty JSON body.

The service verifies the uploaded object through storage metadata, persists the video and processing job, and dispatches the job through the processing service.

The seal response uses the `pending_dispatch` state. The persisted video can move to `queued` after the inference service accepts the job.

The same idempotency key must not create duplicate processing jobs. Uploads outside the caller's organization must not be accessible.

## Processing job dispatch — SCRUM-37

Implementation:
- `src/processing/processing.module.ts`
- `src/processing/processing.service.ts`

The processing service receives the processing job created during upload sealing and submits it through the inference client.

Responsibilities include:

- Passing the processing job payload to the inference client.
- Handling accepted and duplicate job responses.
- Updating the stored video state to `queued` after acceptance.
- Keeping the seal response contract at `pending_dispatch`.
- Avoiding duplicate job creation.
- Preserving pending-dispatch behavior when dispatch cannot be completed.

HTTP retries and signed communication belong to the inference client integration; the processing service does not implement a separate message queue.

## Processing callbacks and media metadata — SCRUM-36

Implementation:
- `src/videos/video-processing-callbacks.service.ts`
- `src/videos/processing-callbacks.ts`

The video processing callback service handles processing lifecycle updates.

| Callback operation | Effect |
|---|---|
| `markCompleted` | Marks the video `ready` and stores returned media metadata |
| `markFailed` | Marks the video `failed` and clears media metadata |
| `applyProgress` | Marks the video `running` and updates its processing stage |

The service stores probe metadata returned by the processing component. Video decoding and probing are not performed by this service.

## Authorized ready-video search scope — SCRUM-36

Implementation:
- `src/videos/search-scope.service.ts`

`resolveSearchScope` restricts the videos available to a search request.

It:
- Restricts results to the caller's organization.
- Restricts results to cameras in the caller's authorized camera scope.
- Returns only videos in the `ready` state.
- Intersects optional requested video IDs with the authorized results.
- Rejects requested camera IDs outside the caller's scope.

The search module consumes this service. The implementation is located under `src/videos`, not `src/search`.

## Video playback — SCRUM-81

Implementation:
- `src/videos/playback.controller.ts`
- `src/videos/playback.service.ts`

Endpoint:

`GET /api/v1/videos/{videoId}/playback-url`

The playback service:
- Checks that the video belongs to the caller's organization.
- Checks that its camera is in the caller's authorized camera scope.
- Returns `CAMERA_NOT_FOUND` for a video outside the authorized scope.
- Returns `VIDEO_NOT_READY` when the video is not ready.
- Generates a signed MinIO GET URL with a 900-second expiry when using MinIO.
- Returns `{ url, expires_at }` without exposing search scores.

### Local fixture fallback

When using local storage, playback returns the configured API fixture URL ending in:

`/api/v1/fixtures/sample.mp4`

The fixture controller serves:

`deployment/fixtures/sample.mp4`

The MP4 fixture must exist for this local playback route to return a video. The expiry metadata in the local fallback is not a substitute for MinIO's signed-URL expiration enforcement.

## Module integration

`VideosModule` brings together the upload, storage, processing, callback, search-scope, and playback services.

The storage module is shared by video upload and playback. The processing module is used by upload sealing to dispatch processing jobs.

## Tests and verification

Run commands from `apps/backend`.

### Build

```powershell
npm run build
```

### Focused storage tests

```powershell
npx vitest run src/storage/storage.service.spec.ts
```

### Upload tests

```powershell
npx vitest run src/videos/uploads.service.spec.ts
```

### Processing tests

```powershell
npx vitest run src/processing/processing.service.spec.ts
```

### Callback tests

```powershell
npx vitest run src/videos/video-processing-callbacks.service.spec.ts
```

### Search-scope tests

```powershell
npx vitest run src/videos/search-scope.service.spec.ts
```

### Playback tests

```powershell
npx vitest run src/videos/playback.service.spec.ts
```

Run the complete configured test suite with the repository's test scripts before merging.

## Integration dependencies and acceptance checks

The implementation and focused unit tests do not by themselves prove that all external services are running.

| Area | Remaining integration verification |
|---|---|
| SCRUM-31 | Run MinIO and verify the real bucket is private and anonymous GET is denied |
| SCRUM-32 | Verify upload and seal against the running database and MinIO |
| SCRUM-37 | Verify dispatch against the integrated inference client and processing service |
| SCRUM-36 | Verify real callback delivery and persistence with the callback component |
| SCRUM-81 | Verify signed playback against a real stored video object and confirm URL expiry |

These are integration checks, not a replacement for the implemented service and unit tests. Coordinate with the relevant team owners for the external components.
