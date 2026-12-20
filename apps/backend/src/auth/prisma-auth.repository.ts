import { Injectable } from '@nestjs/common';
import type { User, Membership } from '@prisma/client';
import { PrismaService } from '../prisma/prisma.service';
import type { CameraScopeRepository } from '../common/auth/camera-scope.repository';
import { isRole } from '../common/auth/permissions';
import type { AuthRepository } from './auth.repository';
import type { UserRow, MembershipRow, OrganizationRow } from './auth.types';

function user(row: User): UserRow {
  return { id: row.id, email: row.email, full_name: row.fullName, password_hash: row.passwordHash, disabled: row.disabled };
}

function membership(row: Membership): MembershipRow {
  if (!isRole(row.role)) throw new Error('Invalid membership role');
  return { user_id: row.userId, organization_id: row.organizationId, role: row.role };
}

@Injectable()
export class PrismaAuthRepository implements AuthRepository {
  constructor(private readonly db: PrismaService) {}

  async findUserByEmail(email: string) {
    const row = await this.db.user.findFirst({ where: { email: { equals: email, mode: 'insensitive' } } });
    return row && user(row);
  }

  async findUserById(id: string) {
    const row = await this.db.user.findUnique({ where: { id } });
    return row && user(row);
  }

  async findOrganization(id: string): Promise<OrganizationRow | null> {
    const row = await this.db.organization.findUnique({ where: { id } });
    if (!row || (row.kind !== 'organization' && row.kind !== 'individual')) return null;
    return { ...row, kind: row.kind };
  }

  async findMembership(userId: string) {
    const row = await this.db.membership.findFirst({ where: { userId } });
    return row && membership(row);
  }

  async findMembershipsByOrganization(organizationId: string) {
    return (await this.db.membership.findMany({ where: { organizationId } })).map(membership);
  }

  async createUser(row: UserRow) {
    return user(await this.db.user.create({ data: {
      id: row.id, email: row.email, fullName: row.full_name, passwordHash: row.password_hash, disabled: row.disabled,
    } }));
  }

  async createMembership(row: MembershipRow) {
    return membership(await this.db.membership.create({ data: {
      userId: row.user_id, organizationId: row.organization_id, role: row.role,
    } }));
  }

  async deleteMembership(userId: string, organizationId: string) {
    await this.db.membership.deleteMany({ where: { userId, organizationId } });
  }
}

@Injectable()
export class PrismaCameraScopeRepository implements CameraScopeRepository {
  constructor(private readonly db: PrismaService) {}

  async findCameraIdsInOrganization(organizationId: string) {
    const cameras = await this.db.camera.findMany({ where: { organizationId }, select: { id: true }, orderBy: { id: 'asc' } });
    return cameras.map(camera => camera.id);
  }

  async findGrantedCameraIds(userId: string) {
    const grants = await this.db.cameraGrant.findMany({ where: { userId }, select: { cameraId: true } });
    return grants.map(grant => grant.cameraId);
  }
}
