import { Link } from 'react-router'

import { useSimilarIncidents } from '../hooks/useKnowledge'
import { similarityLabel } from '../utils/score'

/**
 * "Similar incidents" (OPS-41, shown since OPS-44): past incidents that look
 * like this one, best first, with their validated resolution and confirmed
 * root cause. The list keeps the backend's order (by `score`); the text shows
 * the similarity and names the validated-resolution bonus apart (OPS-60).
 * Reference only: they suggest what to check, not what happened.
 * A failure (e.g. no embedding provider) is shown quietly: the rest of the
 * page still works.
 */
export function SimilarIncidentsPanel({ incidentId }: { incidentId: number }) {
  const similar = useSimilarIncidents(incidentId)
  const results = similar.data?.results ?? []

  return (
    <section className="similar-incidents" aria-label="Similar incidents">
      <h2>Similar incidents</h2>
      {similar.isPending && <p role="status">Looking for similar past incidents…</p>}
      {similar.isError && (
        <p className="muted">Could not look for similar incidents: {similar.error.message}</p>
      )}
      {similar.data && results.length === 0 && (
        <p className="muted">{similar.data.message ?? 'No similar past incidents found.'}</p>
      )}
      {results.length > 0 && (
        <ul className="report__list">
          {results.map((item) => (
            <li key={item.evidence_id} className="similar-incidents__item">
              <Link to={`/incidents/${item.incident_id}`} title={item.evidence_id}>
                {item.key}: {item.title}
              </Link>{' '}
              <span className="muted">
                {similarityLabel(item.similarity, item.resolution_boost)} · {item.status}
              </span>{' '}
              {item.has_validated_resolution && (
                <span className="badge badge--ok">Validated resolution</span>
              )}
              {item.confirmed_root_cause && (
                <p className="similar-incidents__detail">
                  <span className="muted">Confirmed root cause:</span> {item.confirmed_root_cause}
                </p>
              )}
              {item.resolution_summary && (
                <p className="similar-incidents__detail">
                  <span className="muted">Resolution:</span> {item.resolution_summary}
                </p>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
