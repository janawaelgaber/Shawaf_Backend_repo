import { AUTH_REPOSITORY, SeedAuthRepository } from '../../auth/auth.repository';
import { CAMERA_SCOPE_REPOSITORY, SeedCameraScopeRepository } from './camera-scope.repository';
import 'reflect-metadata';
import { Controller, INestApplication, Post, UseGuards } from '@nestjs/common';
import { Test } from '@nestjs/testing';
import { AccessTokenGuard } from '../../auth/access-token.guard';
import { AuthModule } from '../../auth/auth.module';
import { ROLES } from '../../auth/auth.types';
import { ShawafExceptionFilter } from '../errors/shawaf-exception';
import { PERMISSIONS, getPermissionSet, hasPermission } from './permissions';
import { PermissionsGuard, RequirePermission } from './permissions.guard';

// Test-only route. The real invitation route is SCRUM-116.
@Controller('organizations/:organizationId/invitations')
class InvitationRouteStub {
  @Post()
  @UseGuards(AccessTokenGuard, PermissionsGuard)
  @RequirePermission(PERMISSIONS.INVITATIONS_CREATE)
  create() {
    return { data: 'ok' };
  }
}

let app: INestApplication;
let base: string;

beforeEach(async () => {
  app = (await Test.createTestingModule({ imports: [AuthModule], controllers: [InvitationRouteStub] })
    .overrideProvider(CAMERA_SCOPE_REPOSITORY).useValue(new SeedCameraScopeRepository())
    .overrideProvider(AUTH_REPOSITORY).useValue(new SeedAuthRepository())
    .compile())
    .createNestApplication();
  app.useGlobalFilters(new ShawafExceptionFilter());
  app.setGlobalPrefix('api/v1');
  await app.listen(0);
  base = await app.getUrl();
});
afterEach(async () => app.close());

const login = async (email: string) => {
  const res = await fetch(`${base}/api/v1/auth/login`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ email, password: 'Passw0rd!dev' }),
  });
  return (await res.json()).data.access_token as string;
};
const invite = (token: string) =>
  fetch(`${base}/api/v1/organizations/00000000-0000-4000-8000-0000000000a0/invitations`, {
    method: 'POST',
    headers: { authorization: `Bearer ${token}` },
  });

describe('permission_set', () => {
  it('org_admin may manage cameras, invite, upload, and search', () => {
    expect(getPermissionSet('org_admin')).toEqual({
      role: 'org_admin',
      permissions: ['cameras.manage', 'invitations.create', 'videos.upload', 'search.run'],
    });
  });

  it('investigator may search and play video only', () => {
    expect(getPermissionSet('investigator')).toEqual({
      role: 'investigator',
      permissions: ['search.run', 'videos.play'],
    });
    expect(hasPermission('investigator', PERMISSIONS.INVITATIONS_CREATE)).toBe(false);
  });

  it('auditor and platform_admin are defined with no Phase 1 permissions; unknown roles get none', () => {
    expect(getPermissionSet('auditor').permissions).toEqual([]);
    expect(getPermissionSet('platform_admin').permissions).toEqual([]);
    expect(getPermissionSet('intruder').permissions).toEqual([]);
  });
});

describe('invitation route guard', () => {
  it('investigator gets 403', async () => {
    expect((await invite(await login('investigator@demo.local'))).status).toBe(403);
  });

  it('org_admin gets through', async () => {
    expect((await invite(await login('admin@demo.local'))).status).toBe(201);
  });

  it('no token gets 401', async () => {
    const res = await fetch(`${base}/api/v1/organizations/x/invitations`, { method: 'POST' });
    expect(res.status).toBe(401);
  });

  it('the role in the token is one of the four names', async () => {
    for (const email of ['admin@demo.local', 'investigator@demo.local']) {
      const payload = JSON.parse(Buffer.from((await login(email)).split('.')[1], 'base64url').toString());
      expect(ROLES).toContain(payload.role);
    }
  });
});
