import { ForbiddenException, Inject, Injectable, NotFoundException } from '@nestjs/common';
import { createHash, randomBytes, randomUUID } from 'node:crypto';
import { AUTH_REPOSITORY, AuthRepository } from '../auth/auth.repository';
import { AuthService } from '../auth/auth.service';
import { Session } from '../auth/auth.types';
import { hashPassword } from '../auth/password';
import { ErrorCode, ShawafException } from '../common/errors/shawaf-exception';
import { INVITATION_NOTIFIER, InvitationNotifier } from './invitation.notifier';
import { INVITATION_REPOSITORY, InvitationRepository } from './invitation.repository';
import { Invitation, InvitationRecord, InvitationRole } from './invitations.types';

/** Fixed member cap for Phase 1. Plan limits are SCRUM-113 (Phase 2). */
export const MEMBER_CAP = 10;
export const INVITATION_TTL_MS = 7 * 24 * 60 * 60 * 1000;

const ROLES: readonly string[] = ['org_admin', 'investigator'];
const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const hashToken = (token: string): string => createHash('sha256').update(token).digest('hex');
const publicInvitation = (r: InvitationRecord): Invitation => ({
  invitation_id: r.invitation_id,
  email: r.email,
  role: r.role,
  expires_at: r.expires_at,
  status: r.status,
});

@Injectable()
export class OrganizationsService {
  constructor(
    @Inject(INVITATION_REPOSITORY) private readonly invitations: InvitationRepository,
    @Inject(INVITATION_NOTIFIER) private readonly notifier: InvitationNotifier,
    @Inject(AUTH_REPOSITORY) private readonly auth: AuthRepository,
    private readonly authService: AuthService,
  ) {}

  async create(session: Session, organizationId: string, body: { email?: unknown; role?: unknown }) {
    this.assertOwnOrganization(session, organizationId);
    const organization = await this.auth.findOrganization(organizationId);
    if (!organization) throw new NotFoundException();
    if (organization.kind === 'individual') {
      throw new ShawafException(ErrorCode.INVITE_NOT_ALLOWED, 'An individual account cannot invite.');
    }
    if (typeof body?.email !== 'string' || !EMAIL.test(body.email) || typeof body.role !== 'string' || !ROLES.includes(body.role)) {
      throw new ShawafException(ErrorCode.VALIDATION_FAILED, 'email and role (org_admin or investigator) are required.');
    }

    const members = await this.auth.findMembershipsByOrganization(organizationId);
    const pending = (await this.invitations.listByOrganization(organizationId)).filter((r) => r.status === 'pending');
    if (members.length + pending.length >= MEMBER_CAP) {
      throw new ForbiddenException('Member limit reached.');
    }

    const token = this.newToken();
    const record = await this.invitations.create({
      invitation_id: randomUUID(),
      organization_id: organizationId,
      email: body.email.trim().toLowerCase(),
      role: body.role as InvitationRole,
      token_hash: hashToken(token),
      expires_at: this.newExpiry(),
      status: 'pending',
    });
    await this.notifier.send({ email: record.email, token, expires_at: record.expires_at });
    return { invitation_id: record.invitation_id, email: record.email, role: record.role, expires_at: record.expires_at };
  }

  async list(session: Session, organizationId: string) {
    this.assertOwnOrganization(session, organizationId);
    const records = await this.invitations.listByOrganization(organizationId);
    return { items: records.map(publicInvitation) };
  }

  async revoke(session: Session, organizationId: string, invitationId: string) {
    const record = await this.findPending(session, organizationId, invitationId);
    await this.invitations.update({ ...record, status: 'revoked' });
    return { invitation_id: record.invitation_id, status: 'revoked' as const };
  }

  async resend(session: Session, organizationId: string, invitationId: string) {
    const record = await this.findPending(session, organizationId, invitationId);
    const token = this.newToken();
    const updated = await this.invitations.update({ ...record, token_hash: hashToken(token), expires_at: this.newExpiry() });
    await this.notifier.send({ email: updated.email, token, expires_at: updated.expires_at });
    return { invitation_id: updated.invitation_id, expires_at: updated.expires_at };
  }

  /** Accepting creates the user and the membership, then a session. The token works once. */
  async accept(body: { token?: unknown; full_name?: unknown; password?: unknown }) {
    if (
      typeof body?.token !== 'string' || !body.token ||
      typeof body.full_name !== 'string' || !body.full_name.trim() ||
      typeof body.password !== 'string' || !body.password
    ) {
      throw new ShawafException(ErrorCode.VALIDATION_FAILED, 'token, full_name and password are required.');
    }

    const record = await this.invitations.findByTokenHash(hashToken(body.token));
    if (!record || record.status !== 'pending' || Date.parse(record.expires_at) <= Date.now()) {
      throw new ShawafException(ErrorCode.INVALID_CREDENTIALS, 'Invitation is not valid.');
    }
    if (await this.auth.findUserByEmail(record.email)) {
      throw new ShawafException(ErrorCode.VALIDATION_FAILED, 'An account with this email already exists.');
    }

    const user = await this.auth.createUser({
      id: randomUUID(),
      email: record.email,
      password_hash: hashPassword(body.password),
      full_name: body.full_name.trim(),
      disabled: false,
    });
    await this.auth.createMembership({ user_id: user.id, organization_id: record.organization_id, role: record.role });
    await this.invitations.update({ ...record, status: 'accepted' });
    return this.authService.issueSession(user.id);
  }

  /** The last org_admin of an organization cannot be removed. No route calls this yet. */
  async removeMember(organizationId: string, userId: string): Promise<void> {
    const members = await this.auth.findMembershipsByOrganization(organizationId);
    const target = members.find((m) => m.user_id === userId);
    if (!target) throw new NotFoundException();
    if (target.role === 'org_admin' && members.filter((m) => m.role === 'org_admin').length <= 1) {
      throw new ForbiddenException('The last organization admin cannot be removed.');
    }
    await this.auth.deleteMembership(userId, organizationId);
  }

  private assertOwnOrganization(session: Session, organizationId: string): void {
    if (session.organization_id !== organizationId) throw new NotFoundException();
  }

  private async findPending(session: Session, organizationId: string, invitationId: string) {
    this.assertOwnOrganization(session, organizationId);
    const record = await this.invitations.findById(organizationId, invitationId);
    if (!record) throw new NotFoundException();
    if (record.status !== 'pending') {
      throw new ShawafException(ErrorCode.VALIDATION_FAILED, 'Invitation is not pending.');
    }
    return record;
  }

  private newToken(): string {
    return randomBytes(32).toString('base64url');
  }

  private newExpiry(): string {
    return new Date(Date.now() + INVITATION_TTL_MS).toISOString();
  }
}
