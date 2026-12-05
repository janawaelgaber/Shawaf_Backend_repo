export const ROLES = ['org_admin', 'investigator', 'auditor', 'platform_admin'] as const;
export type Role = (typeof ROLES)[number];
export type OrganizationKind = 'individual' | 'organization';

/** Same fields as app.users (SCRUM-22). */
export interface UserRow {
  id: string;
  email: string;
  password_hash: string;
  full_name: string;
  disabled: boolean;
}

/** Same fields as app.memberships (SCRUM-22). */
export interface MembershipRow {
  user_id: string;
  organization_id: string;
  role: Role;
}

/** Same fields as app.organizations (SCRUM-22). */
export interface OrganizationRow {
  id: string;
  name: string;
  kind: OrganizationKind;
}

/** Login `data` from SCRUM-121. */
export interface LoginData {
  access_token: string;
  expires_in: number;
  user: { id: string; email: string; full_name: string };
  organization: { id: string; name: string; kind: OrganizationKind };
  role: Role;
}

/** `GET /auth/me` `data` from SCRUM-121. */
export interface MeData {
  user_id: string;
  organization_id: string;
  role: Role;
  user: { id: string; email: string; full_name: string };
  organization: { id: string; name: string; kind: OrganizationKind };
}

/** Session `{ user_id, organization_id, role }` carried in the access token. */
export interface Session {
  user_id: string;
  organization_id: string;
  role: Role;
}
