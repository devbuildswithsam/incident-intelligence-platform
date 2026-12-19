// Who is signed in, and what they may do (OPS-87, IIAPP-6).
//
// The answer of GET /api/auth/me is cached by TanStack Query under ME_KEY.
// <RequireAuth> fetches it; everything else only *reads* the cache (enabled:
// false), so components don't each ask the server again.

import { useQuery } from '@tanstack/react-query'

import { fetchMe } from '../services/api'
import { ROLE_PERMISSIONS, type Me, type Permission, type Role } from '../types/auth'

export const ME_KEY = ['auth', 'me'] as const

/** Fetch and cache who is signed in. Used by <RequireAuth> and the sign-in page. */
export function useMeQuery() {
  return useQuery({
    queryKey: ME_KEY,
    queryFn: ({ signal }) => fetchMe(signal),
    staleTime: 60_000,
    retry: false,
  })
}

/** The cached answer, without fetching. undefined until <RequireAuth> has it. */
export function useMe(): Me | undefined {
  return useQuery({ queryKey: ME_KEY, queryFn: () => fetchMe(), enabled: false }).data
}

export function roleHas(role: Role, permission: Permission): boolean {
  return ROLE_PERMISSIONS[role].includes(permission)
}

/**
 * Does the current user have `permission`? The backend checks again; this
 * only hides buttons that would be refused. With sign-in off (or before the
 * answer is known), everything is allowed, as before P8.
 */
export function useCan(permission: Permission): boolean {
  const me = useMe()
  if (!me?.auth_enabled) return true
  return me.user !== null && roleHas(me.user.role, permission)
}

/** Where to go after signing in: only paths inside this app (no //evil.example). */
export function safeNext(next: string | null): string {
  if (!next || !next.startsWith('/') || next.startsWith('//') || next.startsWith('/login')) {
    return '/incidents'
  }
  return next
}
