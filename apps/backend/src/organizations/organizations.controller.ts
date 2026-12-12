import { Controller, Get, HttpCode, Param, Post, Req, UseGuards } from '@nestjs/common';
import { AccessTokenGuard, AuthedRequest } from '../auth/access-token.guard';
import { PERMISSIONS } from '../common/auth/permissions';
import { PermissionsGuard, RequirePermission } from '../common/auth/permissions.guard';
import { OrganizationsService } from './organizations.service';

@Controller('organizations/:organizationId/invitations')
@UseGuards(AccessTokenGuard, PermissionsGuard)
@RequirePermission(PERMISSIONS.INVITATIONS_CREATE)
export class OrganizationsController {
  constructor(private readonly organizations: OrganizationsService) {}

  @Post()
  async create(@Req() req: AuthedRequest, @Param('organizationId') organizationId: string) {
    return { data: await this.organizations.create(req.user!, organizationId, req.body) };
  }

  @Get()
  async list(@Req() req: AuthedRequest, @Param('organizationId') organizationId: string) {
    return { data: await this.organizations.list(req.user!, organizationId) };
  }

  @Post(':invitationId/revoke')
  @HttpCode(200)
  async revoke(
    @Req() req: AuthedRequest,
    @Param('organizationId') organizationId: string,
    @Param('invitationId') invitationId: string,
  ) {
    return { data: await this.organizations.revoke(req.user!, organizationId, invitationId) };
  }

  @Post(':invitationId/resend')
  @HttpCode(200)
  async resend(
    @Req() req: AuthedRequest,
    @Param('organizationId') organizationId: string,
    @Param('invitationId') invitationId: string,
  ) {
    return { data: await this.organizations.resend(req.user!, organizationId, invitationId) };
  }
}
