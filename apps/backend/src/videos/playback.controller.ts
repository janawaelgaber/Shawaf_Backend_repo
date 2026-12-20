import type { AuthedRequest } from '../auth/access-token.guard';
import { PrismaService } from '../prisma/prisma.service';
import { ScopedRoute } from '../common/auth/scoped-route';
import {
  Controller,
  NotFoundException,
  Get,
  Param,
  ParseUUIDPipe,
  Req,
  UnauthorizedException,
  Res,
} from '@nestjs/common';
import type { Response } from 'express';
import { resolve } from 'node:path';
import type { CameraScope } from '../common/auth/camera-scope';
import { PlaybackService } from './playback.service';

type ScopedRequest = AuthedRequest & { cameraScope?: CameraScope };

@ScopedRoute()
@Controller('videos')
export class PlaybackController {
  constructor(private readonly playback: PlaybackService, private readonly db: PrismaService) {}

  @Get(':videoId/status')
  async status(@Req() request: ScopedRequest, @Param('videoId', ParseUUIDPipe) id: string) {
    const scope = request.cameraScope;
    if (!scope) throw new UnauthorizedException();
    const video = await this.db.video.findFirst({
      where: { id, cameraId: { in: scope.camera_ids }, camera: { organizationId: scope.organization_id } },
      select: { id: true, state: true, mediaInfo: true },
    });
    if (!video) throw new NotFoundException('Video not found');
    return { data: { video_id: video.id, state: video.state, media_info: video.mediaInfo } };
  }

  @Get(':videoId/playback-url')
  async getPlaybackUrl(
    @Req() request: ScopedRequest,
    @Param('videoId', ParseUUIDPipe) videoId: string,
  ) {
    if (!request.cameraScope || !request.user) {
      throw new UnauthorizedException();
    }

    return { data: await this.playback.createPlaybackUrl(request.cameraScope, videoId, request.user.role) };
  }
}

@Controller('fixtures')
export class PlaybackFixtureController {
  @Get('sample.mp4')
  serveSample(@Res() response: Response) {
    const fixturePath = resolve(
      process.cwd(),
      '../../deployment/fixtures/sample.mp4',
    );

    response.sendFile(fixturePath, (error) => {
      if (error && !response.headersSent) {
        response.status(404).json({
          code: 'PLAYBACK_FIXTURE_NOT_FOUND',
          message: 'The local playback fixture has not been added yet.',
        });
      }
    });
  }
}
