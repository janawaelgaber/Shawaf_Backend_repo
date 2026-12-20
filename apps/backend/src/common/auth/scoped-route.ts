import { applyDecorators, CanActivate, ExecutionContext, Injectable, UnauthorizedException, UseGuards } from '@nestjs/common';
import { AccessTokenGuard, AuthedRequest } from '../../auth/access-token.guard';
import { ErrorCode, ShawafException } from '../errors/shawaf-exception';
import type { CameraScope } from './camera-scope';
import { CameraScopeService } from './camera-scope.service';
import { PermissionsGuard, RequirePermission } from './permissions.guard';
import type { Permission } from './permissions';

@Injectable()
export class CameraScopeGuard implements CanActivate {
  constructor(private readonly scope: CameraScopeService) {}

  async canActivate(context: ExecutionContext) {
    const req = context.switchToHttp().getRequest<AuthedRequest & { cameraScope?: CameraScope }>();
    if (!req.user) throw new UnauthorizedException();
    req.cameraScope = await this.scope.resolveCameraIds(req.user);
    const id = req.params.cameraId;
    if (typeof id === 'string' && !req.cameraScope.camera_ids.includes(id.toLowerCase())) {
      throw new ShawafException(ErrorCode.CAMERA_NOT_FOUND, 'Camera not found');
    }
    return true;
  }
}

export function ScopedRoute(permission?: Permission) {
  return applyDecorators(
    UseGuards(AccessTokenGuard, CameraScopeGuard, PermissionsGuard),
    ...(permission ? [RequirePermission(permission)] : []),
  );
}
