import { Inject, Injectable } from '@nestjs/common';
import { Session } from '../../auth/auth.types';
import { CameraScope } from './camera-scope';
import { CAMERA_SCOPE_REPOSITORY, CameraScopeRepository } from './camera-scope.repository';

/** Jana. SCRUM-27. Site and camera scope only. Case scope is Phase 2. */
@Injectable()
export class CameraScopeService {
  constructor(@Inject(CAMERA_SCOPE_REPOSITORY) private readonly repo: CameraScopeRepository) {}

  /**
   * `org_admin` gets every camera in the caller's organization.
   * `investigator` gets the granted cameras that are in the caller's organization.
   * Any other role gets no cameras in Phase 1.
   * Read on every call, so a grant change applies on the next request without a new token.
   */
  async resolveCameraIds(session: Session): Promise<CameraScope> {
    const organizationCameras = await this.repo.findCameraIdsInOrganization(session.organization_id);

    let cameraIds: string[] = [];
    if (session.role === 'org_admin') {
      cameraIds = organizationCameras;
    } else if (session.role === 'investigator') {
      const granted = new Set(await this.repo.findGrantedCameraIds(session.user_id));
      cameraIds = organizationCameras.filter((id) => granted.has(id));
    }
    return { organization_id: session.organization_id, camera_ids: cameraIds };
  }
}
