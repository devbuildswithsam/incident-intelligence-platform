import type { ReactNode } from 'react'
import { Link } from 'react-router'

import type { Permission } from '../types/auth'
import { useCan, useMe } from './auth'

/**
 * A page only some roles may use (IIAPP-10), e.g. "New incident" for a viewer
 * who typed its address: say so instead of showing a form the API would refuse.
 */
export function RequirePermission({
  permission,
  what,
  children,
}: {
  permission: Permission
  /** What the page does, e.g. "create incidents". */
  what: string
  children: ReactNode
}) {
  const allowed = useCan(permission)
  const me = useMe()
  if (allowed) return children
  return (
    <section>
      <p role="alert">
        Your role{me?.user ? ` (${me.user.role})` : ''} can't {what}. Ask an admin if you need to.
      </p>
      <p>
        <Link to="/incidents">← All incidents</Link>
      </p>
    </section>
  )
}
