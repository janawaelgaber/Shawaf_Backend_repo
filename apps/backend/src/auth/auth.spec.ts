import { CAMERA_SCOPE_REPOSITORY, SeedCameraScopeRepository } from '../common/auth/camera-scope.repository';
import 'reflect-metadata';
import { INestApplication } from '@nestjs/common';
import { Test } from '@nestjs/testing';
import { ShawafExceptionFilter } from '../common/errors/shawaf-exception';
import { AuthModule } from './auth.module';
import { AUTH_REPOSITORY, SeedAuthRepository, SEED_MEMBERSHIPS, SEED_ORGANIZATIONS, SEED_USERS } from './auth.repository';

const PASSWORD = 'Passw0rd!dev';
let app: INestApplication;
let base: string;

async function start(repo?: SeedAuthRepository) {
  let builder = Test.createTestingModule({ imports: [AuthModule] });
  builder.overrideProvider(CAMERA_SCOPE_REPOSITORY).useValue(new SeedCameraScopeRepository())
    .overrideProvider(AUTH_REPOSITORY).useValue(repo ?? new SeedAuthRepository());
  app = (await builder.compile()).createNestApplication();
  app.useGlobalFilters(new ShawafExceptionFilter());
  app.setGlobalPrefix('api/v1');
  await app.listen(0);
  base = await app.getUrl();
}

const post = (path: string, body?: unknown, cookie?: string) =>
  fetch(`${base}/api/v1/auth/${path}`, {
    method: 'POST',
    headers: { 'content-type': 'application/json', ...(cookie ? { cookie } : {}) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
const login = (email: string, password = PASSWORD) => post('login', { email, password });
const cookieOf = (res: Response) => res.headers.getSetCookie()[0].split(';')[0];

afterEach(async () => app.close());

describe('auth', () => {
  beforeEach(() => start());

  it('seed admin gets org_admin, full_name, and an httpOnly refresh cookie', async () => {
    const res = await login('admin@demo.local');
    expect(res.status).toBe(200);
    const { data } = await res.json();
    expect(Object.keys(data).sort()).toEqual(['access_token', 'expires_in', 'organization', 'role', 'user']);
    expect(data.role).toBe('org_admin');
    expect(data.user.full_name).toBe(SEED_USERS[0].full_name);
    expect(Object.keys(data.user).sort()).toEqual(['email', 'full_name', 'id']);
    expect(Object.keys(data.organization).sort()).toEqual(['id', 'kind', 'name']);
    expect(res.headers.getSetCookie()[0]).toMatch(/HttpOnly/i);
  });

  it('seed investigator gets investigator', async () => {
    const { data } = await (await login('investigator@demo.local')).json();
    expect(data.role).toBe('investigator');
  });

  it('wrong password returns INVALID_CREDENTIALS', async () => {
    const res = await login('admin@demo.local', 'nope');
    expect(res.status).toBe(401);
    expect((await res.json()).error.code).toBe('INVALID_CREDENTIALS');
  });

  it('missing fields return VALIDATION_FAILED', async () => {
    const res = await post('login', { email: 'admin@demo.local' });
    expect(res.status).toBe(400);
    expect((await res.json()).error.code).toBe('VALIDATION_FAILED');
  });

  it('returns RATE_LIMITED after repeated failures', async () => {
    for (let i = 0; i < 5; i++) await login('admin@demo.local', 'nope');
    const res = await login('admin@demo.local');
    expect(res.status).toBe(429);
    expect((await res.json()).error.code).toBe('RATE_LIMITED');
  });

  it('refresh rotates; reusing the old token revokes the family', async () => {
    const first = cookieOf(await login('admin@demo.local'));
    const refreshed = await post('refresh', undefined, first);
    expect(refreshed.status).toBe(200);
    expect((await refreshed.json()).data.access_token).toBeTruthy();
    const second = cookieOf(refreshed);

    expect((await post('refresh', undefined, first)).status).toBe(401);
    expect((await post('refresh', undefined, second)).status).toBe(401);
  });

  it('logout returns 204 and the refresh cookie then fails', async () => {
    const cookie = cookieOf(await login('admin@demo.local'));
    expect((await post('logout', undefined, cookie)).status).toBe(204);
    const res = await post('refresh', undefined, cookie);
    expect(res.status).toBe(401);
    expect((await res.json()).error.code).toBe('INVALID_CREDENTIALS');
  });

  it('me returns the session, user and organization; no token is 401', async () => {
    const { data } = await (await login('admin@demo.local')).json();
    const res = await fetch(`${base}/api/v1/auth/me`, { headers: { authorization: `Bearer ${data.access_token}` } });
    expect(res.status).toBe(200);
    const me = (await res.json()).data;
    expect(me).toEqual({
      user_id: data.user.id,
      organization_id: data.organization.id,
      role: 'org_admin',
      user: data.user,
      organization: data.organization,
    });
    expect((await fetch(`${base}/api/v1/auth/me`)).status).toBe(401);
  });
});

describe('auth, disabled account', () => {
  it('returns ACCOUNT_DISABLED', async () => {
    const users = SEED_USERS.map((u) => ({ ...u, disabled: u.email === 'admin@demo.local' }));
    await start(new SeedAuthRepository(users, SEED_MEMBERSHIPS, SEED_ORGANIZATIONS));
    const res = await login('admin@demo.local');
    expect(res.status).toBe(401);
    expect((await res.json()).error.code).toBe('ACCOUNT_DISABLED');
  });
});
