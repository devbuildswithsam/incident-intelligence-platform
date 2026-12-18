import type { ReactNode } from 'react'
import { Navigate, useLocation } from 'react-router'

import { useMeQuery } from './auth'

/**
 * Shows its children only to a signed-in user when sign-in is on; otherwise
 * sends the browser to /login, remembering where it was going.
 *
 * If /api/auth/me can't be answered (the backend is down or older than
 * OPS-85), the app is shown as before: the status page then explains what's
 * wrong, and the API still refuses anything it should.
 */
export function RequireAuth({ children }: { children: ReactNode }) {
  const me = useMeQuery()
  const location = useLocation()

  if (me.isPending) {
    return (
      <p role="status" className="page">
        Loading…
      </p>
    )
  }
  if (me.data?.auth_enabled && me.data.user === null) {
    const next = encodeURIComponent(location.pathname + location.search)
    return <Navigate to={`/login?next=${next}`} replace />
  }
  return children
}
