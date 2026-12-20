import { ScopedRoute } from '../common/auth/scoped-route';
import { Controller, Get, NotFoundException, Param, Req, UnauthorizedException } from '@nestjs/common';
import type { Request } from 'express';
import type { CameraScope } from '../common/auth/camera-scope';
import { SavedSearchService } from './saved-search.service';

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

@ScopedRoute('search.run')
@Controller('search')
export class SavedSearchController {
  constructor(private readonly searches: SavedSearchService) {}

  @Get()
  list(@Req() request: Request & { cameraScope?: CameraScope }) {
    if (!request.cameraScope) throw new UnauthorizedException();
    return this.searches.list(request.cameraScope.organization_id);
  }

  @Get(':searchId')
  get(@Req() request: Request & { cameraScope?: CameraScope }, @Param('searchId') searchId: string) {
    if (!request.cameraScope) throw new UnauthorizedException();
    if (!UUID.test(searchId)) throw new NotFoundException('Search not found');
    return this.searches.get(request.cameraScope.organization_id, searchId.toLowerCase(), request.cameraScope.camera_ids);
  }
}
