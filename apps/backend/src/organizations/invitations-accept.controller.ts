import { Body, Controller, HttpCode, Post, Res } from '@nestjs/common';
import { Response } from 'express';
import { setRefreshCookie } from '../auth/refresh-cookie';
import { OrganizationsService } from './organizations.service';

@Controller('auth/invitations')
export class InvitationsAcceptController {
  constructor(private readonly organizations: OrganizationsService) {}

  @Post('accept')
  @HttpCode(200)
  async accept(
    @Body() body: { token?: unknown; full_name?: unknown; password?: unknown },
    @Res({ passthrough: true }) res: Response,
  ) {
    const { data, refreshToken } = await this.organizations.accept(body);
    setRefreshCookie(res, refreshToken);
    return { data };
  }
}
