export type InvitationRole = 'org_admin' | 'investigator';
export type InvitationStatus = 'pending' | 'accepted' | 'revoked';

/** Stored invitation. The token is kept only as a SHA-256 hash. */
export interface InvitationRecord {
  invitation_id: string;
  organization_id: string;
  email: string;
  role: InvitationRole;
  token_hash: string;
  expires_at: string;
  status: InvitationStatus;
}

/** `invitation` from SCRUM-116. */
export interface Invitation {
  invitation_id: string;
  email: string;
  role: InvitationRole;
  expires_at: string;
  status: InvitationStatus;
}
