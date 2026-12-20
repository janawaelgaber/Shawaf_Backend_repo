// Local demo only. Use the same user IDs and password algorithm as the auth fixtures.
const { PrismaClient } = require('@prisma/client');
const { SEED_USERS, SEED_MEMBERSHIPS, SEED_ORGANIZATIONS } = require('../dist/auth/auth.repository');
const { SEED_CAMERA_IDS } = require('../dist/common/auth/camera-scope.repository');
const db = new PrismaClient();

async function seed(tx) {
  const organizationId = SEED_ORGANIZATIONS[0].id;
  await tx.organization.createMany({ data: [...SEED_ORGANIZATIONS,
    { id: '00000000-0000-4000-8000-0000000000a1', kind: 'individual', name: 'Demo Individual' },
  ], skipDuplicates: true });
  await tx.user.createMany({ data: SEED_USERS.map(u => ({
    id: u.id, email: u.email, passwordHash: u.password_hash, fullName: u.full_name, disabled: u.disabled,
  })), skipDuplicates: true });
  await tx.membership.createMany({ data: SEED_MEMBERSHIPS.map(m => ({
    userId: m.user_id, organizationId: m.organization_id, role: m.role,
  })), skipDuplicates: true });
  const siteId = '00000000-0000-4000-8000-0000000000d1';
  await tx.site.createMany({ data: [{ id: siteId, organizationId, name: 'Demo Site' }], skipDuplicates: true });
  await tx.camera.createMany({ data: SEED_CAMERA_IDS.map((id, i) => ({
    id, organizationId, siteId, displayName: 'Demo Camera ' + (i + 1),
  })), skipDuplicates: true });
  const userId = SEED_MEMBERSHIPS.find(m => m.role === 'investigator').user_id;
  await tx.cameraGrant.createMany({ data: SEED_CAMERA_IDS.map(cameraId => ({ cameraId, userId })), skipDuplicates: true });
}

if (process.env.NODE_ENV === 'production' || !['127.0.0.1', 'localhost', 'postgres'].includes(new URL(process.env.DATABASE_URL).hostname)) {
  throw new Error('Demo accounts are for local development only');
}
db.$transaction(seed).finally(() => db.$disconnect());
