// Mirrors the sign-in and user schemas in backend/app/api/auth.py and users.py.

export type Role = 'viewer' | 'engineer' | 'lead' | 'admin'

export const ROLES: readonly Role[] = ['viewer', 'engineer', 'lead', 'admin']

/** The permissions of backend/app/core/permissions.py (IIAPP-6). */
export type Permission =
  | 'account:self'
  | 'incident:read'
  | 'incident:write'
  | 'investigation:run'
  | 'investigation:manage'
  | 'rootcause:confirm'
  | 'action:create'
  | 'action:approve'
  | 'action:execute'
  | 'knowledge:read'
  | 'knowledge:write'
  | 'knowledge:manage'
  | 'tool:call'
  | 'eval:run'
  | 'user:manage'

const VIEWER: readonly Permission[] = ['account:self', 'incident:read', 'knowledge:read']
const ENGINEER: readonly Permission[] = [
  ...VIEWER,
  'incident:write',
  'investigation:run',
  'action:create',
  'action:execute',
  'knowledge:write',
  'tool:call',
]
const LEAD: readonly Permission[] = [
  ...ENGINEER,
  'rootcause:confirm',
  'action:approve',
  'investigation:manage',
  'eval:run',
]

/** The permission matrix, mirrored to hide controls the API would refuse. */
export const ROLE_PERMISSIONS: Record<Role, readonly Permission[]> = {
  viewer: VIEWER,
  engineer: ENGINEER,
  lead: LEAD,
  admin: [...LEAD, 'user:manage', 'knowledge:manage'],
}

/** What a new API token may do unless more is asked for. */
export const DEFAULT_TOKEN_SCOPES: readonly Permission[] = ['incident:read', 'knowledge:read']

export interface User {
  id: number
  email: string
  display_name: string
  role: Role
}

/** GET /api/auth/me */
export interface Me {
  auth_enabled: boolean
  user: User | null
  /** Sign-in is on, but no user exists yet (a fresh install). */
  needs_first_admin?: boolean
}

/** A user as an admin sees them (GET /api/users). */
export interface ManagedUser extends User {
  is_active: boolean
  created_at: string
  last_login_at: string | null
}

/** A personal API token (OPS-88), as GET /api/auth/tokens lists it. */
export interface ApiToken {
  id: number
  name: string
  /** The first characters, e.g. "opk_AbCd", to tell tokens apart. */
  prefix: string
  created_at: string
  expires_at: string | null
  last_used_at: string | null
  revoked_at: string | null
  active: boolean
  /** What the token may do (IIAPP-6), never more than its owner's role. */
  scopes: Permission[]
}

/** POST /api/auth/tokens: the token itself, shown this once. */
export interface NewApiToken extends ApiToken {
  token: string
}
