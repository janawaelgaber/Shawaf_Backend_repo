# apps/backend

NestJS on port 4000. Public prefix `/api/v1`. Callbacks stay on `/internal/v1`.

| Path | Owner |
|---|---|
| `src/auth`, `src/users`, `src/organizations`, `src/health`, `src/common/auth`, `src/config` | Jana |
| `prisma/`, `src/storage`, `src/cameras`, `src/videos`, `src/clips` | Rokayya |
| `src/common/hmac`, `src/inference-client`, `src/internal-callbacks`, `src/search`, `src/alerts` | Labib |
| `src/cases`, `src/notifications` | Phase 2. Not imported. |

`prisma/schema.prisma` lists the columns the tickets already name. Rokayya runs the migration for the ticket that writes the table. Session, invitation, and seal-idempotency tables are not in this schema. She and Jana choose those layouts on their tickets.

```bash
npm install
npx prisma generate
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

### Seed users (until SCRUM-22 is migrated)

| Email | Role |
|---|---|
| `admin@demo.local` | `org_admin` |
| `investigator@demo.local` | `investigator` |

Password for both: `Passw0rd!dev`. `SeedAuthRepository` in `src/auth/auth.repository.ts` stands in for `app.users`, `app.memberships`, and `app.organizations`. Replace it with a Prisma implementation of `AuthRepository` when SCRUM-22 lands. The response shape does not change.

### Configuration

`JWT_SECRET` (see `deployment/.env.example`). Access token lifetime is 900 seconds and the refresh cookie lasts 7 days (`src/config/config.ts`).

Refresh sessions are kept in memory for now, so they reset when the server restarts.

## CI (SCRUM-21)

`.github/workflows/backend.yml` runs on pull requests that touch `apps/backend`, `contracts`, or the workflow file: install, Prisma generate, unit test, build, and the OpenAPI drift check. The drift check runs `npm run openapi:drift` once that script exists. The Python workflow is `ai.yml` and is not part of this file.

## Tests

`npm test` runs the Jest suites in `src/`.

## Roles and permissions (SCRUM-26)

`src/common/auth/permissions.ts` maps a role to its permissions. `org_admin`: `cameras.manage`, `invitations.create`, `videos.upload`, `search.run`. `investigator`: `search.run`, `videos.play`. `auditor` and `platform_admin` are defined for Phase 2 and have none yet.

Protect a route with `@UseGuards(AccessTokenGuard, PermissionsGuard)` and `@RequirePermission(...)`. A missing permission returns 403. A foreign id still returns 404 from the scope check.

## Camera scope (SCRUM-27)

`CameraScopeService.resolveCameraIds(session)` returns `{ organization_id, camera_ids }`. `org_admin` gets every camera in the organization. `investigator` gets the granted cameras that belong to the organization. It reads on every call, so a grant change applies on the next request. `SeedCameraScopeRepository` stands in for `app.cameras` and `app.camera_grants`; replace it with a Prisma implementation of `CameraScopeRepository` when those tables are migrated.
<<<<<<< HEAD

## Invitations (SCRUM-116)

`src/organizations/`. Routes under `/api/v1`: `POST|GET /organizations/{organizationId}/invitations`, `POST .../{invitationId}/revoke`, `POST .../{invitationId}/resend`, and `POST /auth/invitations/accept`. The four organization routes need the `invitations.create` permission (`org_admin`). An individual organization gets 403 `INVITE_NOT_ALLOWED`. The token is stored as a SHA-256 hash and expires after 7 days. It works once. The member cap is fixed (`MEMBER_CAP`); plan limits are SCRUM-113.

No email is sent yet. `InvitationNotifier` receives the plain token and the stand-in does nothing, so the token is never returned by the API. Invitations are kept in memory (`InMemoryInvitationRepository`); replace it with a table behind the same methods.

`OrganizationsService.removeMember` refuses to remove the last `org_admin`. No route calls it yet.

## Isolation test (SCRUM-29)

`test/isolation.spec.ts` uses two seed organizations. A foreign camera id returns 404 on a camera route and in `resolveSearchScope`; the caller's own camera is allowed for `org_admin`. The camera route in the test is a stub that applies the `CameraScopeService` rule. Point the test at the real camera route once it uses `AccessTokenGuard` and the scope. It needs no Redis, broker, or vector store.
=======
>>>>>>> a896342709b84c70cabb0a268cd99e2af76ddf94
