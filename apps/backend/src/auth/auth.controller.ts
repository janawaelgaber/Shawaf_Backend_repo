import { Body, Controller, Get, HttpCode, Post, Req, Res, UseGuards } from '@nestjs/common';
import { Request, Response } from 'express';
import { ErrorCode, ShawafException } from '../common/errors/shawaf-exception';
import { AccessTokenGuard, AuthedRequest } from './access-token.guard';
import { AuthService } from './auth.service';
import { clearRefreshCookie, readRefreshCookie, setRefreshCookie } from './refresh-cookie';

@Controller('auth')
export class AuthController {
  constructor(private readonly auth: AuthService) {}

  @Post('login')
  @HttpCode(200)
  async login(
    @Body() body: { email?: unknown; password?: unknown },
    @Req() req: Request,
    @Res({ passthrough: true }) res: Response,
  ) {
    if (typeof body?.email !== 'string' || !body.email || typeof body?.password !== 'string' || !body.password) {
      throw new ShawafException(ErrorCode.VALIDATION_FAILED, 'email and password are required.');
    }
    const { data, refreshToken } = await this.auth.login(body.email, body.password, req.ip ?? 'unknown');
    setRefreshCookie(res, refreshToken);
    return { data };
  }

  @Post('refresh')
  @HttpCode(200)
  async refresh(@Req() req: Request, @Res({ passthrough: true }) res: Response) {
    try {
      const { data, refreshToken } = await this.auth.refresh(readRefreshCookie(req));
      setRefreshCookie(res, refreshToken);
      return { data };
    } catch (error) {
      clearRefreshCookie(res);
      throw error;
    }
  }

  @Post('logout')
  @HttpCode(204)
  logout(@Req() req: Request, @Res({ passthrough: true }) res: Response): void {
    this.auth.logout(readRefreshCookie(req));
    clearRefreshCookie(res);
  }

  @Get('me')
  @UseGuards(AccessTokenGuard)
  async me(@Req() req: AuthedRequest) {
    return { data: await this.auth.me(req.authSession!) };
  }
}
