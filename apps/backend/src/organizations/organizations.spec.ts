import { CAMERA_SCOPE_REPOSITORY, SeedCameraScopeRepository } from '../common/auth/camera-scope.repository';
import 'reflect-metadata';
import { INestApplication } from '@nestjs/common';
import { Test } from '@nestjs/testing';
import { AUTH_REPOSITORY, SeedAuthRepository } from '../auth/auth.repository';
import { AuthModule } from '../auth/auth.module';
import { hashPassword } from '../auth/password';
import { MembershipRow, OrganizationRow, UserRow } from '../auth/auth.types';
import { ShawafExceptionFilter } from '../common/errors/shawaf-exception';
import { INVITATION_NOTIFIER } from './invitation.notifier';
import { INVITATION_REPOSITORY, InMemoryInvitationRepository } from './invitation.repository';
import { MEMBER_CAP, OrganizationsService } from './organizations.service';
import { OrganizationsModule } from './organizations.module';

const PASSWORD = 'Passw0rd!dev';
const ORG_A = '10000000-0000-4000-8000-000000000001';
const ORG_B = '10000000-0000-4000-8000-000000000002';
const ORG_I = '10000000-0000-4000-8000-000000000003';
const user = (n: number, email: string): UserRow => ({
  id: `20000000-0000-4000-8000-00000000000${n}`,
  email,
  password_hash: hashPassword(PASSWORD),
  full_name: email,
  disabled: false,
});
const adminA = user(1, 'admin-a@test.local');
const investigatorA = user(2, 'inv-a@test.local');
const adminB = user(3, 'admin-b@test.local');
const adminI = user(4, 'admin-i@test.local');

let app: INestApplication;
let base: string;
let auth: SeedAuthRepository;
let invitations: InMemoryInvitationRepository;
let sent: { email: string; token: string; expires_at: string }[];

beforeEach(async () => {
  const orgs: OrganizationRow[] = [
    { id: ORG_A, name: 'Org A', kind: 'organization' },
    { id: ORG_B, name: 'Org B', kind: 'organization' },
    { id: ORG_I, name: 'Individual', kind: 'individual' },
  ];
  const members: MembershipRow[] = [
    { user_id: adminA.id, organization_id: ORG_A, role: 'org_admin' },
    { user_id: investigatorA.id, organization_id: ORG_A, role: 'investigator' },
    { user_id: adminB.id, organization_id: ORG_B, role: 'org_admin' },
    { user_id: adminI.id, organization_id: ORG_I, role: 'org_admin' },
  ];
  auth = new SeedAuthRepository([adminA, investigatorA, adminB, adminI], members, orgs);
  invitations = new InMemoryInvitationRepository();
  sent = [];

  app = (
    await Test.createTestingModule({ imports: [AuthModule, OrganizationsModule] })
      .overrideProvider(CAMERA_SCOPE_REPOSITORY).useValue(new SeedCameraScopeRepository())
      .overrideProvider(AUTH_REPOSITORY).useValue(auth)
      .overrideProvider(INVITATION_REPOSITORY).useValue(invitations)
      .overrideProvider(INVITATION_NOTIFIER).useValue({ send: async (i: (typeof sent)[number]) => void sent.push(i) })
      .compile()
  ).createNestApplication();
  app.useGlobalFilters(new ShawafExceptionFilter());
  app.setGlobalPrefix('api/v1');
  await app.listen(0);
  base = await app.getUrl();
});
afterEach(async () => app.close());

const call = (method: string, path: string, token?: string, body?: unknown) =>
  fetch(`${base}/api/v1${path}`, {
    method,
    headers: { 'content-type': 'application/json', ...(token ? { authorization: `Bearer ${token}` } : {}) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
const login = async (email: string, password = PASSWORD) => {
  const res = await call('POST', '/auth/login', undefined, { email, password });
  return (await res.json()).data.access_token as string;
};
const invite = (token: string, org: string, email = 'new@test.local', role = 'investigator') =>
  call('POST', `/organizations/${org}/invitations`, token, { email, role });
const accept = (token: string, extra: object = {}) =>
  call('POST', '/auth/invitations/accept', undefined, { token, full_name: 'New Person', password: 'NewPassw0rd!', ...extra });

describe('create', () => {
  it('individual account gets 403 INVITE_NOT_ALLOWED', async () => {
    const res = await invite(await login(adminI.email), ORG_I);
    expect(res.status).toBe(403);
    expect((await res.json()).error.code).toBe('INVITE_NOT_ALLOWED');
  });

  it('organization admin gets 201 with the SCRUM-116 body, and the token is stored hashed', async () => {
    const res = await invite(await login(adminA.email), ORG_A);
    expect(res.status).toBe(201);
    const { data } = await res.json();
    expect(Object.keys(data).sort()).toEqual(['email', 'expires_at', 'invitation_id', 'role']);
    expect(Date.parse(data.expires_at)).toBeGreaterThan(Date.now());
    expect(sent).toHaveLength(1);
    const stored = (await invitations.listByOrganization(ORG_A))[0];
    expect(stored.token_hash).not.toBe(sent[0].token);
    expect(JSON.stringify(stored)).not.toContain(sent[0].token);
  });

  it('investigator gets 403', async () => {
    expect((await invite(await login(investigatorA.email), ORG_A)).status).toBe(403);
  });

  it('another organization path returns 404', async () => {
    expect((await invite(await login(adminA.email), ORG_B)).status).toBe(404);
  });

  it('bad body returns VALIDATION_FAILED', async () => {
    const res = await invite(await login(adminA.email), ORG_A, 'not-an-email');
    expect(res.status).toBe(400);
    expect((await res.json()).error.code).toBe('VALIDATION_FAILED');
  });

  it('stops at the fixed member cap', async () => {
    const token = await login(adminA.email);
    const room = MEMBER_CAP - 2;
    for (let i = 0; i < room; i++) expect((await invite(token, ORG_A, `p${i}@test.local`)).status).toBe(201);
    expect((await invite(token, ORG_A, 'one-too-many@test.local')).status).toBe(403);
  });
});

describe('accept', () => {
  it('works once, returns login data, and the token then fails', async () => {
    const admin = await login(adminA.email);
    await invite(admin, ORG_A, 'new@test.local', 'investigator');
    const token = sent[0].token;

    const res = await accept(token);
    expect(res.status).toBe(200);
    expect(res.headers.getSetCookie()[0]).toMatch(/HttpOnly/i);
    const { data } = await res.json();
    expect(Object.keys(data).sort()).toEqual(['access_token', 'expires_in', 'organization', 'role', 'user']);
    expect(data.role).toBe('investigator');
    expect(data.user).toMatchObject({ email: 'new@test.local', full_name: 'New Person' });
    expect(data.organization.id).toBe(ORG_A);

    expect((await accept(token)).status).toBe(401);
    expect(await login('new@test.local', 'NewPassw0rd!')).toBeTruthy();
    expect((await invitations.listByOrganization(ORG_A))[0].status).toBe('accepted');
  });

  it('an expired token fails', async () => {
    await invite(await login(adminA.email), ORG_A);
    const [record] = await invitations.listByOrganization(ORG_A);
    await invitations.update({ ...record, expires_at: new Date(Date.now() - 1000).toISOString() });
    expect((await accept(sent[0].token)).status).toBe(401);
  });

  it('an unknown token fails and missing fields are VALIDATION_FAILED', async () => {
    expect((await accept('nope')).status).toBe(401);
    const res = await call('POST', '/auth/invitations/accept', undefined, { token: 'x' });
    expect(res.status).toBe(400);
  });
});

describe('list, revoke, resend', () => {
  it('list returns invitations with status', async () => {
    const admin = await login(adminA.email);
    await invite(admin, ORG_A);
    const res = await call('GET', `/organizations/${ORG_A}/invitations`, admin);
    expect(res.status).toBe(200);
    const { data } = await res.json();
    expect(data.items).toHaveLength(1);
    expect(Object.keys(data.items[0]).sort()).toEqual(['email', 'expires_at', 'invitation_id', 'role', 'status']);
    expect(data.items[0].status).toBe('pending');
  });

  it('revoke returns status revoked and the token fails', async () => {
    const admin = await login(adminA.email);
    const { data: created } = await (await invite(admin, ORG_A)).json();
    const res = await call('POST', `/organizations/${ORG_A}/invitations/${created.invitation_id}/revoke`, admin, {});
    expect(res.status).toBe(200);
    expect((await res.json()).data).toEqual({ invitation_id: created.invitation_id, status: 'revoked' });
    expect((await accept(sent[0].token)).status).toBe(401);
  });

  it('resend returns a new expiry and a new token; the old token fails', async () => {
    const admin = await login(adminA.email);
    const { data: created } = await (await invite(admin, ORG_A)).json();
    const res = await call('POST', `/organizations/${ORG_A}/invitations/${created.invitation_id}/resend`, admin, {});
    expect(res.status).toBe(200);
    const { data } = await res.json();
    expect(Object.keys(data).sort()).toEqual(['expires_at', 'invitation_id']);
    expect(sent).toHaveLength(2);
    expect((await accept(sent[0].token)).status).toBe(401);
    expect((await accept(sent[1].token)).status).toBe(200);
  });

  it('an invitation id from another organization returns 404', async () => {
    const adminToken = await login(adminA.email);
    const { data: created } = await (await invite(adminToken, ORG_A)).json();
    const other = await login(adminB.email);
    for (const action of ['revoke', 'resend']) {
      expect((await call('POST', `/organizations/${ORG_B}/invitations/${created.invitation_id}/${action}`, other, {})).status).toBe(404);
      expect((await call('POST', `/organizations/${ORG_A}/invitations/${created.invitation_id}/${action}`, other, {})).status).toBe(404);
    }
    expect((await call('GET', `/organizations/${ORG_A}/invitations`, other)).status).toBe(404);
  });
});

describe('last admin', () => {
  it('cannot be removed, but can once another admin exists', async () => {
    const service = app.get(OrganizationsService);
    await expect(service.removeMember(ORG_A, adminA.id)).rejects.toThrow('last organization admin');

    await invite(await login(adminA.email), ORG_A, 'second@test.local', 'org_admin');
    await accept(sent[0].token);
    await expect(service.removeMember(ORG_A, adminA.id)).resolves.toBeUndefined();
  });

  it('a non-admin can be removed', async () => {
    await expect(app.get(OrganizationsService).removeMember(ORG_A, investigatorA.id)).resolves.toBeUndefined();
  });
});
