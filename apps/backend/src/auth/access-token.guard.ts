import { CanActivate, ExecutionContext, Injectable } from '@nestjs/common';
import { JwtService } from '@nestjs/jwt';
import { Request } from 'express';
import { ErrorCode, ShawafException } from '../common/errors/shawaf-exception';
import { nestConfig } from '../config/config';
import { isRole } from '../common/auth/permissions';
import { Role, Session } from './auth.types';

export interface AuthedRequest extends Request {
  user?: Session;
}

/** Verifies the Bearer access token and attaches `{ user_id, organization_id, role }`. */
@Injectable()
export class AccessTokenGuard implements CanActivate {
  constructor(private readonly jwt: JwtService) {}

  canActivate(context: ExecutionContext): boolean {
    const req = context.switchToHttp().getRequest<AuthedRequest>();
    const [scheme, token] = (req.headers.authorization ?? '').split(' ');
    if (scheme !== 'Bearer' || !token) {
      throw new ShawafException(ErrorCode.INVALID_CREDENTIALS, 'Missing access token.');
    }
    try {
      const payload = this.jwt.verify<{ sub: string; organization_id: string; role: Role }>(token, {
        secret: nestConfig.jwtSecret,
      });
      if (!isRole(payload.role)) {
        throw new ShawafException(ErrorCode.INVALID_CREDENTIALS, 'Access token is not valid.');
      }
      req.user = { user_id: payload.sub, organization_id: payload.organization_id, role: payload.role };
      return true;
    } catch {
      throw new ShawafException(ErrorCode.INVALID_CREDENTIALS, 'Access token is not valid.');
    }
  }
}
