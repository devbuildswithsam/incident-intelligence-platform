import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { NavLink, Outlet, useNavigate } from 'react-router'

import { ME_KEY, useCan, useMe } from '../auth/auth'
import { signOut } from '../services/api'
import type { Me } from '../types/auth'

/**
 * The frame around every page: top bar with navigation, then the current
 * page. <Outlet /> is where React Router renders the page for the URL.
 * NavLink adds the "active" class to the link of the current section.
 * With sign-in on (OPS-87) the bar also shows who is signed in.
 */
export function Layout() {
  const isAdmin = useCan('user:manage')
  const canSeeEvaluation = useCan('eval:run')
  const me = useMe()
  return (
    <>
      <header className="topbar">
        <NavLink to="/incidents" className="topbar__brand">
          Incident Intelligence
        </NavLink>
        <nav aria-label="Main">
          <NavLink to="/incidents">Incidents</NavLink>
          <NavLink to="/knowledge">Knowledge</NavLink>
          {canSeeEvaluation && <NavLink to="/evaluation">Evaluation</NavLink>}
          <NavLink to="/status">System status</NavLink>
          {me?.auth_enabled && isAdmin && <NavLink to="/users">Users</NavLink>}
        </nav>
        {me?.auth_enabled && me.user && <UserMenu me={me} />}
      </header>
      {me?.auth_enabled && me.user?.role === 'viewer' && (
        <p className="readonly-note" role="note">
          You have read-only access (viewer). Ask an admin if you need to change things.
        </p>
      )}
      <main className="page">
        <Outlet />
      </main>
    </>
  )
}

function UserMenu({ me }: { me: Me }) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [busy, setBusy] = useState(false)
  const user = me.user!

  const leave = async () => {
    setBusy(true)
    try {
      await signOut()
    } finally {
      queryClient.clear() // nothing of this user's data stays in memory
      queryClient.setQueryData<Me>(ME_KEY, { auth_enabled: true, user: null })
      void navigate('/login', { replace: true })
    }
  }

  return (
    <div className="topbar__user">
      <NavLink to="/account" title={user.email}>
        {user.display_name}
      </NavLink>
      <span className="badge badge--status">{user.role}</span>
      <button
        type="button"
        className="button--secondary"
        disabled={busy}
        onClick={() => void leave()}
      >
        Sign out
      </button>
    </div>
  )
}
