// Mirrors the sign-in and user schemas in backend/app/api/auth.py and users.py.

export type Role = 'viewer' | 'engineer' | 'admin'

export const ROLES: readonly Role[] = ['viewer', 'engineer', 'admin']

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
}

/** POST /api/auth/tokens: the token itself, shown this once. */
export interface NewApiToken extends ApiToken {
  token: string
}
