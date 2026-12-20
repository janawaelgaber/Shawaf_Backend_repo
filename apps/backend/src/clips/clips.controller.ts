import type { AuthedRequest } from '../auth/access-token.guard';
import { ScopedRoute } from '../common/auth/scoped-route';
import { Controller, Param, ParseUUIDPipe, Post, Req, Res, UnauthorizedException } from '@nestjs/common';
import type { Response } from 'express';
import type { CameraScope } from '../common/auth/camera-scope';
import { ClipsService } from './clips.service';

type ScopedRequest = AuthedRequest & { cameraScope?: CameraScope };

/**
 * SCRUM-82. POST /api/v1/search-results/:resultId/clip
 * 200 { data: { url, expires_at } } when the clip is ready.
 * 202 { data: { state: 'queued', url: null, expires_at: null } } until SCRUM-136 delivers clip_ref.
 * Calling again is safe: a ready clip is returned without being cut again.
 */
@ScopedRoute()
@Controller('search-results')
export class ClipsController {
  constructor(private readonly clips: ClipsService) {}

  @Post(':resultId/clip')
  async requestClip(
    @Req() request: ScopedRequest,
    @Param('resultId', ParseUUIDPipe) resultId: string,
    @Res({ passthrough: true }) response: Response,
  ) {
    if (!request.cameraScope || !request.user) {
      throw new UnauthorizedException();
    }
    const result = await this.clips.requestClip(request.cameraScope, resultId, request.user.role, response.locals.requestId);
    response.status(result.status);
    return result.body;
  }
}
