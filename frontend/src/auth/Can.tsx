import type { ReactNode } from 'react'

import type { Permission } from '../types/auth'
import { useCan } from './auth'

/**
 * Shows `children` only to users whose role has `permission` (OPS-87,
 * IIAPP-6), else `fallback`. With sign-in off everyone sees everything, as
 * before P8. This only hides controls that would be refused: the API checks
 * again.
 */
export function Can({
  permission,
  children,
  fallback = null,
}: {
  permission: Permission
  children: ReactNode
  fallback?: ReactNode
}) {
  return useCan(permission) ? children : fallback
}
