import { HttpCode } from '@nestjs/common';
import { InferenceClient } from '../inference-client/inference.client';
import type { LiveStream } from './cameras.service';
import { RequirePermission } from '../common/auth/permissions.guard';
import { ScopedRoute } from '../common/auth/scoped-route';
import {
  Body,
  Controller,
  Get,
  Param,
  ParseUUIDPipe,
  Post,
  Put,
  Req,
  UnauthorizedException,
} from '@nestjs/common';
import { Request } from 'express';
import { CamerasService } from './cameras.service';
import { CreateSiteDto, CreateCameraDto } from './dto/create-media.dto';
import {
  UpsertStreamDto,
  UpsertDetectionRulesDto,
} from './dto/stream.dto';

type AuthenticatedRequest = Request & {
  cameraScope: { camera_ids: string[] };
  user?: {
    user_id: string;
    organization_id: string;
    role: string;
  };
};

@ScopedRoute()
@Controller()
export class CamerasController {
  constructor(
    private readonly camerasService: CamerasService,
    private readonly inference: InferenceClient,
  ) {}

  private async synchronize(req: AuthenticatedRequest, stream: LiveStream) {
    await this.inference.putLiveStream(this.organizationId(req), stream, req.res?.locals.requestId);
    return { data: stream };
  }

  private organizationId(req: AuthenticatedRequest): string {
    const id = req.user?.organization_id;
    if (!id) throw new UnauthorizedException();
    return id;
  }

  @RequirePermission('cameras.manage')
  @Post('sites')
  async createSite(@Req() req: AuthenticatedRequest, @Body() dto: CreateSiteDto) {
    return { data: await this.camerasService.createSite(this.organizationId(req), dto) };
  }

  @RequirePermission('cameras.manage')
  @Post('cameras')
  async createCamera(@Req() req: AuthenticatedRequest, @Body() dto: CreateCameraDto) {
    return { data: await this.camerasService.createCamera(this.organizationId(req), dto) };
  }

  @Get('cameras')
  async listCameras(@Req() req: AuthenticatedRequest) {
    return {
      data: { items: (await this.camerasService.listCameras(this.organizationId(req))).filter(c => req.cameraScope.camera_ids.includes(c.id)) },
    };
  }

  @Get('cameras/:cameraId')
  async getCamera(
    @Req() req: AuthenticatedRequest,
    @Param('cameraId', new ParseUUIDPipe()) cameraId: string,
  ) {
    return { data: await this.camerasService.getCamera(this.organizationId(req), cameraId) };
  }

  @RequirePermission('cameras.manage')
  @Put('cameras/:cameraId/stream')
  async upsertStream(
    @Req() req: AuthenticatedRequest,
    @Param('cameraId', new ParseUUIDPipe()) cameraId: string,
    @Body() dto: UpsertStreamDto,
  ) {
    const stream = await this.camerasService.upsertStream(this.organizationId(req), cameraId, dto);
    return this.synchronize(req, stream);
  }

  @RequirePermission('cameras.manage')
  @Put('cameras/:cameraId/detection-rules')
  async upsertDetectionRules(
    @Req() req: AuthenticatedRequest,
    @Param('cameraId', new ParseUUIDPipe()) cameraId: string,
    @Body() dto: UpsertDetectionRulesDto,
  ) {
    const stream = await this.camerasService.upsertDetectionRules(this.organizationId(req), cameraId, dto);
    return this.synchronize(req, stream);
  }

  @RequirePermission('cameras.manage')
  @HttpCode(200)
  @Post('cameras/:cameraId/monitoring/start')
  async startMonitoring(
    @Req() req: AuthenticatedRequest,
    @Param('cameraId', new ParseUUIDPipe()) cameraId: string,
  ) {
    const stream = await this.camerasService.setMonitoring(this.organizationId(req), cameraId, 'on');
    return this.synchronize(req, stream);
  }

  @RequirePermission('cameras.manage')
  @HttpCode(200)
  @Post('cameras/:cameraId/monitoring/stop')
  async stopMonitoring(
    @Req() req: AuthenticatedRequest,
    @Param('cameraId', new ParseUUIDPipe()) cameraId: string,
  ) {
    const stream = await this.camerasService.setMonitoring(this.organizationId(req), cameraId, 'off');
    return this.synchronize(req, stream);
  }
}
