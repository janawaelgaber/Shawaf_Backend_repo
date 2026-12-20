import { CanActivate, ExecutionContext, ForbiddenException, Injectable, SetMetadata } from '@nestjs/common';
import { Reflector } from '@nestjs/core';
import type { Role } from '../../auth/auth.types';
import { AuthedRequest } from '../../auth/access-token.guard';
import { ErrorCode, ShawafException } from '../errors/shawaf-exception';
import { Permission, hasPermission } from './permissions';

const REQUIRED_PERMISSION = 'required_permission';

/** For resources looked up by ID, call this after checking ownership (SCRUM-26). */
export function enforcePermission(role: Role, permission: Permission) {
  if (!hasPermission(role, permission)) {
    throw new ForbiddenException('Missing permission.');
  }
}

/** Marks a route with the permission it needs. Use with AccessTokenGuard first, then PermissionsGuard. */
export const RequirePermission = (permission: Permission) => SetMetadata(REQUIRED_PERMISSION, permission);

/** Returns 403 when the session role lacks the route's permission. Object-level 404s stay in the scope check. */
@Injectable()
export class PermissionsGuard implements CanActivate {
  constructor(private readonly reflector: Reflector) {}

  canActivate(context: ExecutionContext): boolean {
    const required = this.reflector.getAllAndOverride<Permission | undefined>(REQUIRED_PERMISSION, [
      context.getHandler(),
      context.getClass(),
    ]);
    if (!required) return true;

    const user = context.switchToHttp().getRequest<AuthedRequest>().user;
    if (!user) {
      throw new ShawafException(ErrorCode.INVALID_CREDENTIALS, 'Missing session.');
    }
    enforcePermission(user.role, required);
    return true;
  }
}
