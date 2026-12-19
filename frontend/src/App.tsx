import { Navigate, Route, Routes } from 'react-router'

import { RequireAuth } from './auth/RequireAuth'
import { RequirePermission } from './auth/RequirePermission'
import { Layout } from './components/Layout'
import { AccountPage } from './pages/AccountPage'
import { EditIncidentPage } from './pages/EditIncidentPage'
import { EvaluationPage } from './pages/EvaluationPage'
import { IncidentDetailPage } from './pages/IncidentDetailPage'
import { IncidentListPage } from './pages/IncidentListPage'
import { KnowledgePage } from './pages/KnowledgePage'
import { LoginPage } from './pages/LoginPage'
import { NewIncidentPage } from './pages/NewIncidentPage'
import { StatusPage } from './pages/StatusPage'
import { UsersPage } from './pages/UsersPage'

// URL -> page. Every page is drawn inside <Layout> (top bar + navigation),
// behind <RequireAuth>: with sign-in on, a signed-out browser goes to /login
// first (OPS-87). /login itself is outside both.
// The router itself (BrowserRouter) is set up in main.tsx, so tests can use a
// MemoryRouter instead.
export default function App() {
  return (
    <Routes>
      <Route path="login" element={<LoginPage />} />
      <Route
        element={
          <RequireAuth>
            <Layout />
          </RequireAuth>
        }
      >
        <Route index element={<Navigate to="/incidents" replace />} />
        <Route path="incidents" element={<IncidentListPage />} />
        <Route
          path="incidents/new"
          element={
            <RequirePermission permission="incident:write" what="create incidents">
              <NewIncidentPage />
            </RequirePermission>
          }
        />
        <Route path="incidents/:id" element={<IncidentDetailPage />} />
        <Route
          path="incidents/:id/edit"
          element={
            <RequirePermission permission="incident:write" what="edit incidents">
              <EditIncidentPage />
            </RequirePermission>
          }
        />
        <Route path="knowledge" element={<KnowledgePage />} />
        <Route path="status" element={<StatusPage />} />
        <Route path="evaluation" element={<EvaluationPage />} />
        <Route path="users" element={<UsersPage />} />
        <Route path="account" element={<AccountPage />} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  )
}

function NotFound() {
  return (
    <section>
      <h1>Page not found</h1>
      <p className="muted">There's nothing at this address.</p>
    </section>
  )
}
