import type { Role } from '../auth/auth.types';
import { enforcePermission } from '../common/auth/permissions.guard';
import { Injectable } from '@nestjs/common';
import type { CameraScope } from '../common/auth/camera-scope';
import { ErrorCode, ShawafException } from '../common/errors/shawaf-exception';
import { CallbackDatabase } from '../internal-callbacks/callback-database';
import { StorageService } from '../storage/storage.service';

const PLAYBACK_EXPIRY_SECONDS = 900;

@Injectable()
export class PlaybackService {
  constructor(
    private readonly database: CallbackDatabase,
    private readonly storage: StorageService,
  ) {}

  async createPlaybackUrl(scope: CameraScope, videoId: string, role: Role) {
    const video = await this.database.video.findFirst({
      where: {
        id: videoId.toLowerCase(),
        camera: { organizationId: scope.organization_id },
      },
      select: {
        cameraId: true,
        state: true,
      },
    });

    if (
      !video ||
      !scope.camera_ids.some(
        (cameraId) => cameraId.toLowerCase() === video.cameraId.toLowerCase(),
      )
    ) {
      throw new ShawafException(
        ErrorCode.CAMERA_NOT_FOUND,
        'Video was not found in the authorized camera scope',
      );
    }

    enforcePermission(role, 'videos.play');

    if (video.state !== 'ready') {
      throw new ShawafException(
        ErrorCode.VIDEO_NOT_READY,
        'Video is not ready for playback',
      );
    }

    const expiresAt = new Date(
      Date.now() + PLAYBACK_EXPIRY_SECONDS * 1000,
    ).toISOString();

    const key = this.storage.buildOriginalVideoKey(videoId);

    const url =
      process.env.STORAGE_DRIVER === 'minio'
        ? await this.storage.signedGetUrl(key, PLAYBACK_EXPIRY_SECONDS)
        : `${(process.env.PUBLIC_API_BASE_URL ?? 'http://localhost:4000').replace(/\/+$/, '')}/api/v1/fixtures/sample.mp4`;

    return {
      url,
      expires_at: expiresAt,
    };
  }
}
