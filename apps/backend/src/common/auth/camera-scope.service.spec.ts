import { SEED_ORGANIZATIONS, SEED_USERS } from '../../auth/auth.repository';
import { Session } from '../../auth/auth.types';
import {
  SEED_CAMERA_IDS,
  SeedCamera,
  SeedCameraGrant,
  SeedCameraScopeRepository,
} from './camera-scope.repository';
import { CameraScopeService } from './camera-scope.service';

const ORG_A = SEED_ORGANIZATIONS[0].id;
const ORG_B = '00000000-0000-4000-8000-0000000000a1';
const [ADMIN, INVESTIGATOR] = [SEED_USERS[0].id, SEED_USERS[1].id];
const [CAM_1, CAM_2] = SEED_CAMERA_IDS;
const FOREIGN_CAM = '00000000-0000-4000-8000-0000000000c9';

const admin: Session = { user_id: ADMIN, organization_id: ORG_A, role: 'org_admin' };
const investigator: Session = { user_id: INVESTIGATOR, organization_id: ORG_A, role: 'investigator' };

function build(cameras: SeedCamera[], grants: SeedCameraGrant[]) {
  return new CameraScopeService(new SeedCameraScopeRepository(cameras, grants));
}

describe('resolveCameraIds', () => {
  const cameras: SeedCamera[] = [
    { id: CAM_1, organization_id: ORG_A },
    { id: CAM_2, organization_id: ORG_A },
    { id: FOREIGN_CAM, organization_id: ORG_B },
  ];

  it('default seed gives org_admin and investigator the same two cameras', async () => {
    const service = new CameraScopeService(new SeedCameraScopeRepository());
    expect((await service.resolveCameraIds(admin)).camera_ids).toEqual([CAM_1, CAM_2]);
    expect((await service.resolveCameraIds(investigator)).camera_ids).toEqual([CAM_1, CAM_2]);
  });

  it('org_admin gets every camera in the organization and none from another', async () => {
    const scope = await build(cameras, []).resolveCameraIds(admin);
    expect(scope).toEqual({ organization_id: ORG_A, camera_ids: [CAM_1, CAM_2] });
    expect(scope.camera_ids).not.toContain(FOREIGN_CAM);
  });

  it('investigator gets only granted cameras', async () => {
    const service = build(cameras, [{ user_id: INVESTIGATOR, camera_id: CAM_1 }]);
    expect((await service.resolveCameraIds(investigator)).camera_ids).toEqual([CAM_1]);
  });

  it('a grant on a camera of another organization is not in the list', async () => {
    const service = build(cameras, [
      { user_id: INVESTIGATOR, camera_id: CAM_1 },
      { user_id: INVESTIGATOR, camera_id: FOREIGN_CAM },
    ]);
    expect((await service.resolveCameraIds(investigator)).camera_ids).toEqual([CAM_1]);
  });

  it('another user\'s grants are ignored', async () => {
    const service = build(cameras, [{ user_id: ADMIN, camera_id: CAM_2 }]);
    expect((await service.resolveCameraIds(investigator)).camera_ids).toEqual([]);
  });

  it('a grant change applies on the next call with the same session', async () => {
    const grants: SeedCameraGrant[] = [{ user_id: INVESTIGATOR, camera_id: CAM_1 }];
    const service = build(cameras, grants);
    expect((await service.resolveCameraIds(investigator)).camera_ids).toEqual([CAM_1]);
    grants.push({ user_id: INVESTIGATOR, camera_id: CAM_2 });
    expect((await service.resolveCameraIds(investigator)).camera_ids).toEqual([CAM_1, CAM_2]);
    grants.length = 0;
    expect((await service.resolveCameraIds(investigator)).camera_ids).toEqual([]);
  });

  it('other roles get no cameras in Phase 1', async () => {
    const service = build(cameras, [{ user_id: ADMIN, camera_id: CAM_1 }]);
    const auditor: Session = { ...admin, role: 'auditor' };
    expect((await service.resolveCameraIds(auditor)).camera_ids).toEqual([]);
  });
});
