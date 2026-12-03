import { Injectable } from '@nestjs/common';
import type { CameraScope } from '../common/auth/camera-scope';
import { ErrorCode, ShawafException } from '../common/errors/shawaf-exception';
import { CallbackDatabase } from '../internal-callbacks/callback-database';

@Injectable()
export class SearchScopeService {
  constructor(private readonly database: CallbackDatabase) {}

  async resolveSearchScope(
    scope: CameraScope,
    videoIds: string[] | null,
    cameraIds: string[] | null,
  ): Promise<{ authorized_video_ids: string[] }> {
    const grantedCameras = new Set(
      scope.camera_ids.map((id) => id.toLowerCase()),
    );

    const requestedCameras = cameraIds?.map((id) => id.toLowerCase()) ?? null;

    if (requestedCameras?.some((id) => !grantedCameras.has(id))) {
      throw new ShawafException(
        ErrorCode.CAMERA_NOT_FOUND,
        'Camera is outside the authorized scope',
      );
    }

    const videos = await this.database.video.findMany({
      where: {
        state: 'ready',
        camera: { organizationId: scope.organization_id },
        cameraId: { in: requestedCameras ?? [...grantedCameras] },
        ...(videoIds === null
          ? {}
          : { id: { in: videoIds.map((id) => id.toLowerCase()) } }),
      },
      select: { id: true },
      orderBy: { id: 'asc' },
    });

    return { authorized_video_ids: videos.map((video) => video.id) };
  }
}
