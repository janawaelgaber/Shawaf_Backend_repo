import 'reflect-metadata';
import { INestApplication } from '@nestjs/common';
import { Test } from '@nestjs/testing';
import { CamerasController } from '../src/cameras/cameras.controller';
import { CamerasService } from '../src/cameras/cameras.service';
import { InferenceClient } from '../src/inference-client/inference.client';
import { AUTH_REPOSITORY, SeedAuthRepository } from '../src/auth/auth.repository';
import { AuthModule } from '../src/auth/auth.module';
import { hashPassword } from '../src/auth/password';
import { CAMERA_SCOPE_REPOSITORY, SeedCameraScopeRepository } from '../src/common/auth/camera-scope.repository';
import { CameraScopeService } from '../src/common/auth/camera-scope.service';
import { ShawafExceptionFilter } from '../src/common/errors/shawaf-exception';
import { CallbackDatabase } from '../src/internal-callbacks/callback-database';
import { SearchScopeService } from '../src/videos/search-scope.service';

// Two seed organizations, one admin and one camera each. No Redis, broker, vector store, or cases.
const PASSWORD = 'Passw0rd!dev';
const ORG_A = '30000000-0000-4000-8000-000000000001';
const ORG_B = '30000000-0000-4000-8000-000000000002';
const CAMERA_A = '40000000-0000-4000-8000-000000000001';
const CAMERA_B = '40000000-0000-4000-8000-000000000002';
const VIDEO_A = '50000000-0000-4000-8000-000000000001';
const admin = (n: number, email: string) => ({
  id: `60000000-0000-4000-8000-00000000000${n}`,
  email,
  password_hash: hashPassword(PASSWORD),
  full_name: email,
  disabled: false,
});
const adminA = admin(1, 'admin-a@test.local');
const adminB = admin(2, 'admin-b@test.local');

let app: INestApplication;
let base: string;

beforeAll(async () => {
  app = (
    await Test.createTestingModule({
      imports: [AuthModule],
      controllers: [CamerasController],
      providers: [
        // Deliberately permissive to ensure the real guard enforces tenant isolation.
        { provide: CamerasService, useValue: { getCamera: async (_org: string, id: string) => ({ id }) } },
        { provide: InferenceClient, useValue: {} },
      ],
    })
      .overrideProvider(AUTH_REPOSITORY)
      .useValue(
        new SeedAuthRepository(
          [adminA, adminB],
          [
            { user_id: adminA.id, organization_id: ORG_A, role: 'org_admin' },
            { user_id: adminB.id, organization_id: ORG_B, role: 'org_admin' },
          ],
          [
            { id: ORG_A, name: 'Org A', kind: 'organization' },
            { id: ORG_B, name: 'Org B', kind: 'organization' },
          ],
        ),
      )
      .overrideProvider(CAMERA_SCOPE_REPOSITORY)
      .useValue(
        new SeedCameraScopeRepository(
          [
            { id: CAMERA_A, organization_id: ORG_A },
            { id: CAMERA_B, organization_id: ORG_B },
          ],
          [],
        ),
      )
      .compile()
  ).createNestApplication();
  app.useGlobalFilters(new ShawafExceptionFilter());
  app.setGlobalPrefix('api/v1');
  await app.listen(0);
  base = await app.getUrl();
});
afterAll(async () => app.close());

const login = async (email: string) => {
  const res = await fetch(`${base}/api/v1/auth/login`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ email, password: PASSWORD }),
  });
  return (await res.json()).data.access_token as string;
};
const getCamera = async (token: string, cameraId: string) =>
  (await fetch(`${base}/api/v1/cameras/${cameraId}`, { headers: { authorization: `Bearer ${token}` } })).status;

// Fake database for Rokayya's resolveSearchScope. It answers like the real query for the seed data.
const fakeDatabase = {
  video: {
    findMany: async (args: { where: { camera: { organizationId: string }; cameraId: { in: string[] } } }) =>
      args.where.camera.organizationId === ORG_A && args.where.cameraId.in.includes(CAMERA_A) ? [{ id: VIDEO_A }] : [],
  },
} as unknown as CallbackDatabase;

describe('tenant isolation: camera route', () => {
  it('a foreign camera id returns 404', async () => {
    expect(await getCamera(await login(adminA.email), CAMERA_B)).toBe(404);
    expect(await getCamera(await login(adminB.email), CAMERA_A)).toBe(404);
  });

  it("the caller's own camera id is allowed for org_admin", async () => {
    expect(await getCamera(await login(adminA.email), CAMERA_A)).toBe(200);
    expect(await getCamera(await login(adminB.email), CAMERA_B)).toBe(200);
  });
});

describe('tenant isolation: search scope', () => {
  const searchScope = new SearchScopeService(fakeDatabase);
  const scopeOf = async (email: string) => {
    const token = await login(email);
    const payload = JSON.parse(Buffer.from(token.split('.')[1], 'base64url').toString());
    return app.get(CameraScopeService).resolveCameraIds({
      user_id: payload.sub,
      organization_id: payload.organization_id,
      role: payload.role,
    });
  };

  it('a foreign camera id in the search filter returns 404', async () => {
    const scope = await scopeOf(adminA.email);
    expect(scope.camera_ids).toEqual([CAMERA_A]);
    await expect(searchScope.resolveSearchScope(scope, null, [CAMERA_B])).rejects.toMatchObject({ status: 404 });
  });

  it("the caller's own camera id resolves to its authorized videos", async () => {
    const scope = await scopeOf(adminA.email);
    await expect(searchScope.resolveSearchScope(scope, null, [CAMERA_A])).resolves.toEqual({
      authorized_video_ids: [VIDEO_A],
    });
  });
});

describe('test_report', () => {
  it('{ foreign_camera: 404, own_camera: 200 }', async () => {
    const token = await login(adminA.email);
    expect({ foreign_camera: await getCamera(token, CAMERA_B), own_camera: await getCamera(token, CAMERA_A) }).toEqual({
      foreign_camera: 404,
      own_camera: 200,
    });
  });
});
