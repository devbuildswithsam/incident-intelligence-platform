// Who is signed in, and what they may do (OPS-87).
//
// The answer of GET /api/auth/me is cached by TanStack Query under ME_KEY.
// <RequireAuth> fetches it; everything else only *reads* the cache (enabled:
// false), so components don't each ask the server again.

import { useQuery } from '@tanstack/react-query'

import { fetchMe } from '../services/api'
import { ROLES, type Me, type Role } from '../types/auth'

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

export function roleAtLeast(role: Role, needed: Role): boolean {
  return ROLES.indexOf(role) >= ROLES.indexOf(needed)
}

/**
 * May the current user do something that needs `needed`? The backend checks
 * again; this only hides buttons that would be refused. With sign-in off (or
 * before the answer is known), everything is allowed, as before P8.
 */
export function useCan(needed: Role): boolean {
  const me = useMe()
  if (!me?.auth_enabled) return true
  return me.user !== null && roleAtLeast(me.user.role, needed)
}

/** Where to go after signing in: only paths inside this app (no //evil.example). */
export function safeNext(next: string | null): string {
  if (!next || !next.startsWith('/') || next.startsWith('//') || next.startsWith('/login')) {
    return '/incidents'
  }
  return next
}
