import { ScopedRoute } from '../common/auth/scoped-route';
import { Controller, Get, Req, UnauthorizedException } from '@nestjs/common';
import type { Request } from 'express';
import type { CameraScope } from '../common/auth/camera-scope';
import { AlertsService } from './alerts.service';

@ScopedRoute()
@Controller('alerts')
export class AlertsController {
  constructor(private readonly alerts: AlertsService) {}

  @Get()
  list(@Req() request: Request & { cameraScope?: CameraScope }) {
    // SCRUM-27 supplies the scope after authenticating the request.
    const { cameraScope } = request;
    if (!cameraScope) {
      throw new UnauthorizedException();
    }

    return this.alerts.listNew(cameraScope);
  }
}
