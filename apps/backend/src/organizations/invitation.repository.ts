import { InvitationRecord } from './invitations.types';

export const INVITATION_REPOSITORY = Symbol('INVITATION_REPOSITORY');

/** Invitation store. The columns are Jana's choice (SCRUM-116). */
export interface InvitationRepository {
  create(record: InvitationRecord): Promise<InvitationRecord>;
  findById(organizationId: string, invitationId: string): Promise<InvitationRecord | null>;
  findByTokenHash(tokenHash: string): Promise<InvitationRecord | null>;
  listByOrganization(organizationId: string): Promise<InvitationRecord[]>;
  update(record: InvitationRecord): Promise<InvitationRecord>;
}

/** In memory for now. Replace with a table behind the same methods. */
export class InMemoryInvitationRepository implements InvitationRepository {
  private readonly records: InvitationRecord[] = [];

  async create(record: InvitationRecord): Promise<InvitationRecord> {
    this.records.push({ ...record });
    return record;
  }
  async findById(organizationId: string, invitationId: string): Promise<InvitationRecord | null> {
    const found = this.records.find((r) => r.organization_id === organizationId && r.invitation_id === invitationId);
    return found ? { ...found } : null;
  }
  async findByTokenHash(tokenHash: string): Promise<InvitationRecord | null> {
    const found = this.records.find((r) => r.token_hash === tokenHash);
    return found ? { ...found } : null;
  }
  async listByOrganization(organizationId: string): Promise<InvitationRecord[]> {
    return this.records.filter((r) => r.organization_id === organizationId).map((r) => ({ ...r }));
  }
  async update(record: InvitationRecord): Promise<InvitationRecord> {
    const index = this.records.findIndex((r) => r.invitation_id === record.invitation_id);
    if (index >= 0) this.records[index] = { ...record };
    return record;
  }
}
