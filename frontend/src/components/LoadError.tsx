import { Link } from 'react-router'

import { ApiError } from '../services/api'

/** "Not found" for a 404, otherwise the error message with a Retry button. */
export function LoadError({ error, onRetry }: { error: Error | null; onRetry?: () => void }) {
  if (error === null || (error instanceof ApiError && error.status === 404)) {
    return (
      <section>
        <h1>Incident not found</h1>
        <p className="muted">It may have been mistyped, or it doesn't exist.</p>
        <Link to="/incidents">← All incidents</Link>
      </section>
    )
  }
  return (
    <div role="alert" className="panel panel--error">
      <strong>Could not load the incident.</strong>
      <p>{error.message}</p>
      {onRetry && (
        <button type="button" onClick={onRetry}>
          Retry
        </button>
      )}
    </div>
  )
}
