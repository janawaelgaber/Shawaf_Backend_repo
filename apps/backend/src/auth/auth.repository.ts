import { hashPassword } from './password';
import { MembershipRow, OrganizationRow, UserRow } from './auth.types';

export const AUTH_REPOSITORY = Symbol('AUTH_REPOSITORY');

/**
 * Access to rows of app.users, app.memberships, app.organizations (SCRUM-22).
 * Swap SeedAuthRepository for a Prisma implementation when SCRUM-22 is migrated.
 */
export interface AuthRepository {
  findUserByEmail(email: string): Promise<UserRow | null>;
  findUserById(id: string): Promise<UserRow | null>;
  findMembership(userId: string): Promise<MembershipRow | null>;
  findOrganization(id: string): Promise<OrganizationRow | null>;
  findMembershipsByOrganization(organizationId: string): Promise<MembershipRow[]>;
  createUser(user: UserRow): Promise<UserRow>;
  createMembership(membership: MembershipRow): Promise<MembershipRow>;
  deleteMembership(userId: string, organizationId: string): Promise<void>;
}

const SEED_PASSWORD = 'Passw0rd!dev';
const DEMO_ORG_ID = '00000000-0000-4000-8000-0000000000a0';
const ADMIN_ID = '00000000-0000-4000-8000-0000000000b1';
const INVESTIGATOR_ID = '00000000-0000-4000-8000-0000000000b2';

export const SEED_USERS: UserRow[] = [
  { id: ADMIN_ID, email: 'admin@demo.local', password_hash: hashPassword(SEED_PASSWORD), full_name: 'Demo Admin', disabled: false },
  { id: INVESTIGATOR_ID, email: 'investigator@demo.local', password_hash: hashPassword(SEED_PASSWORD), full_name: 'Demo Investigator', disabled: false },
];
export const SEED_MEMBERSHIPS: MembershipRow[] = [
  { user_id: ADMIN_ID, organization_id: DEMO_ORG_ID, role: 'org_admin' },
  { user_id: INVESTIGATOR_ID, organization_id: DEMO_ORG_ID, role: 'investigator' },
];
export const SEED_ORGANIZATIONS: OrganizationRow[] = [
  { id: DEMO_ORG_ID, name: 'Demo Organization', kind: 'organization' },
];

/** Stand-in until SCRUM-22 is migrated. Remove when the tables exist. */
export class SeedAuthRepository implements AuthRepository {
  constructor(
    private readonly users: UserRow[] = [...SEED_USERS],
    private readonly memberships: MembershipRow[] = [...SEED_MEMBERSHIPS],
    private readonly organizations: OrganizationRow[] = [...SEED_ORGANIZATIONS],
  ) {}

  async findUserByEmail(email: string): Promise<UserRow | null> {
    return this.users.find((u) => u.email.toLowerCase() === email.toLowerCase()) ?? null;
  }
  async findUserById(id: string): Promise<UserRow | null> {
    return this.users.find((u) => u.id === id) ?? null;
  }
  async findMembership(userId: string): Promise<MembershipRow | null> {
    return this.memberships.find((m) => m.user_id === userId) ?? null;
  }
  async findOrganization(id: string): Promise<OrganizationRow | null> {
    return this.organizations.find((o) => o.id === id) ?? null;
  }
  async findMembershipsByOrganization(organizationId: string): Promise<MembershipRow[]> {
    return this.memberships.filter((m) => m.organization_id === organizationId);
  }
  async createUser(user: UserRow): Promise<UserRow> {
    this.users.push(user);
    return user;
  }
  async createMembership(membership: MembershipRow): Promise<MembershipRow> {
    this.memberships.push(membership);
    return membership;
  }
  async deleteMembership(userId: string, organizationId: string): Promise<void> {
    const index = this.memberships.findIndex((m) => m.user_id === userId && m.organization_id === organizationId);
    if (index >= 0) this.memberships.splice(index, 1);
  }
}
