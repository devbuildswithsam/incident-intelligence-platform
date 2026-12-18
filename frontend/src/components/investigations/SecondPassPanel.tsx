import type { Attempt } from '../../types/investigation'

function score(attempt: Attempt): string {
  return attempt.citation_score === null
    ? 'no citations'
    : `citation score ${Math.round(attempt.citation_score * 100)}%`
}

function unsupported(attempt: Attempt): string {
  const count = attempt.unsupported_claims ?? 0
  return `${count} unsupported claim${count === 1 ? '' : 's'}`
}

/**
 * The second pass (OPS-63): the first report was weak, so Incident Intelligence fetched
 * more log lines and asked the model once more (never more than once). Both
 * attempts are listed; the one that wasn't kept can still be read.
 */
export function SecondPassPanel({ attempts }: { attempts: Attempt[] }) {
  const first = attempts.find((a) => a.number === 1)
  const second = attempts.find((a) => a.number === 2)
  if (!first || !second) return null
  const other = attempts.find((a) => !a.kept && a.report)
  const lines = second.extra_lines ?? 0

  return (
    <section className="second-pass" aria-label="Second pass">
      <h3>Second pass</h3>
      <p>
        The first report was weak ({score(first)}, {unsupported(first)}), so Incident Intelligence
        added {lines} more log line{lines === 1 ? '' : 's'} to the evidence and asked the AI once
        more.
      </p>
      <ul className="report__list">
        <li>
          Attempt 1: {score(first)}, {unsupported(first)}
          {first.kept ? ' · kept: this report' : ' · not kept'}
        </li>
        <li>
          Attempt 2:{' '}
          {second.error ? (
            <>failed ({second.error})</>
          ) : (
            <>
              {score(second)}, {unsupported(second)}
              {second.kept ? ' · kept: this report' : " · not kept (it wasn't better supported)"}
            </>
          )}
        </li>
      </ul>
      {other?.report && (
        <details>
          <summary>Read attempt {other.number} (not kept)</summary>
          <p>{other.report.summary}</p>
          {other.report.suspected_causes.length > 0 && (
            <ul className="report__list">
              {other.report.suspected_causes.map((cause, i) => (
                <li key={i}>
                  <strong>{cause.title}</strong> ({cause.confidence} confidence):{' '}
                  {cause.explanation}
                </li>
              ))}
            </ul>
          )}
        </details>
      )}
    </section>
  )
}
