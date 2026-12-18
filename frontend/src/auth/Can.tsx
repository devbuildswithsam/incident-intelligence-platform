import type { ReactNode } from 'react'

import type { Role } from '../types/auth'
import { useCan } from './auth'

/**
 * Shows `children` only to users with at least `role` (OPS-87), else
 * `fallback`. With sign-in off everyone sees everything, as before P8. This
 * only hides controls that would be refused: the API checks the role again.
 */
export function Can({
  role,
  children,
  fallback = null,
}: {
  role: Role
  children: ReactNode
  fallback?: ReactNode
}) {
  return useCan(role) ? children : fallback
}
