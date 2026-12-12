import { SEED_ORGANIZATIONS, SEED_USERS } from '../../auth/auth.repository';

export const CAMERA_SCOPE_REPOSITORY = Symbol('CAMERA_SCOPE_REPOSITORY');

/**
 * Read side of app.cameras (SCRUM-30) and app.camera_grants (SCRUM-22).
 * Swap SeedCameraScopeRepository for a Prisma implementation when those tables are migrated.
 */
export interface CameraScopeRepository {
  findCameraIdsInOrganization(organizationId: string): Promise<string[]>;
  findGrantedCameraIds(userId: string): Promise<string[]>;
}

/** Same shape as app.cameras rows (id, organization_id). */
export interface SeedCamera {
  id: string;
  organization_id: string;
}

/** Same shape as app.camera_grants rows. */
export interface SeedCameraGrant {
  user_id: string;
  camera_id: string;
}

// Stand-in ids. Replace with the ids from Rokayya's seed when SCRUM-30 lands.
export const SEED_CAMERA_IDS = [
  '00000000-0000-4000-8000-0000000000c1',
  '00000000-0000-4000-8000-0000000000c2',
] as const;

const DEMO_ORG_ID = SEED_ORGANIZATIONS[0].id;
const INVESTIGATOR_ID = SEED_USERS[1].id;

export const SEED_CAMERAS: SeedCamera[] = SEED_CAMERA_IDS.map((id) => ({ id, organization_id: DEMO_ORG_ID }));
export const SEED_CAMERA_GRANTS: SeedCameraGrant[] = SEED_CAMERA_IDS.map((camera_id) => ({
  user_id: INVESTIGATOR_ID,
  camera_id,
}));

/** Stand-in until SCRUM-30 and SCRUM-22 are migrated. Reads the lists on every call. */
export class SeedCameraScopeRepository implements CameraScopeRepository {
  constructor(
    private readonly cameras: SeedCamera[] = SEED_CAMERAS,
    private readonly grants: SeedCameraGrant[] = SEED_CAMERA_GRANTS,
  ) {}

  async findCameraIdsInOrganization(organizationId: string): Promise<string[]> {
    return this.cameras.filter((c) => c.organization_id === organizationId).map((c) => c.id);
  }

  async findGrantedCameraIds(userId: string): Promise<string[]> {
    return this.grants.filter((g) => g.user_id === userId).map((g) => g.camera_id);
  }
}
