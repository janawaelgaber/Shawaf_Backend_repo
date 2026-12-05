import { Role, ROLES } from '../../auth/auth.types';

/** Jana. SCRUM-26. Permissions attached to a role. */
export const PERMISSIONS = {
  CAMERAS_MANAGE: 'cameras.manage',
  INVITATIONS_CREATE: 'invitations.create',
  VIDEOS_UPLOAD: 'videos.upload',
  SEARCH_RUN: 'search.run',
  VIDEOS_PLAY: 'videos.play',
} as const;

export type Permission = (typeof PERMISSIONS)[keyof typeof PERMISSIONS];

/** `{ role, permissions }` from SCRUM-26. */
export interface PermissionSet {
  role: string;
  permissions: Permission[];
}

// Phase 1 roles are org_admin and investigator. auditor and platform_admin stay
// defined for Phase 2 and hold no permissions yet.
const ROLE_PERMISSIONS: Record<Role, readonly Permission[]> = {
  org_admin: [
    PERMISSIONS.CAMERAS_MANAGE,
    PERMISSIONS.INVITATIONS_CREATE,
    PERMISSIONS.VIDEOS_UPLOAD,
    PERMISSIONS.SEARCH_RUN,
  ],
  investigator: [PERMISSIONS.SEARCH_RUN, PERMISSIONS.VIDEOS_PLAY],
  auditor: [],
  platform_admin: [],
};

export function isRole(value: unknown): value is Role {
  return typeof value === 'string' && (ROLES as readonly string[]).includes(value);
}

export function getPermissionSet(role: string): PermissionSet {
  return { role, permissions: isRole(role) ? [...ROLE_PERMISSIONS[role]] : [] };
}

export function hasPermission(role: string, permission: Permission): boolean {
  return getPermissionSet(role).permissions.includes(permission);
}
