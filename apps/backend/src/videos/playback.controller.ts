import {
  Controller,
  Get,
  Param,
  ParseUUIDPipe,
  Req,
  UnauthorizedException,
  Res,
} from '@nestjs/common';
import type { Request, Response } from 'express';
import { resolve } from 'node:path';
import type { CameraScope } from '../common/auth/camera-scope';
import { PlaybackService } from './playback.service';

type ScopedRequest = Request & { cameraScope?: CameraScope };

@Controller('videos')
export class PlaybackController {
  constructor(private readonly playback: PlaybackService) {}

  @Get(':videoId/playback-url')
  getPlaybackUrl(
    @Req() request: ScopedRequest,
    @Param('videoId', ParseUUIDPipe) videoId: string,
  ) {
    if (!request.cameraScope) {
      throw new UnauthorizedException();
    }

    return this.playback.createPlaybackUrl(request.cameraScope, videoId);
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
