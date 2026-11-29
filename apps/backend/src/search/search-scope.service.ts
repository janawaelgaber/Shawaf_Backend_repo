import { Injectable } from '@nestjs/common';
import type { CameraScope } from '../common/auth/camera-scope';
import { ErrorCode, ShawafException } from '../common/errors/shawaf-exception';
import { CallbackDatabase } from '../internal-callbacks/callback-database';

@Injectable()
export class SearchScopeService {
  constructor(private readonly database: CallbackDatabase) {}

  // SCRUM-36 can replace this resolver when its video scope service is available.
  async resolveSearchScope(scope: CameraScope, videoIds: string[] | null, cameraIds: string[] | null) {
    const grantedCameras = new Set(scope.camera_ids.map((id) => id.toLowerCase()));
    if (cameraIds?.some((id) => !grantedCameras.has(id))) {
      throw new ShawafException(ErrorCode.CAMERA_NOT_FOUND, 'Camera is outside the authorized scope');
    }

    const videos = await this.database.video.findMany({
      where: {
        state: 'ready',
        camera: { organizationId: scope.organization_id },
        cameraId: { in: cameraIds ?? [...grantedCameras] },
        ...(videoIds === null ? {} : { id: { in: videoIds } }),
      },
      select: { id: true },
      orderBy: { id: 'asc' },
    });
    return { authorized_video_ids: videos.map((video) => video.id) };
  }
}
