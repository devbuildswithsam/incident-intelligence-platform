import type { EvidenceCheck, EvidenceLevel } from '../../types/investigation'

const LEVEL_LABELS: Record<EvidenceLevel, string> = {
  none: 'Nothing to analyse',
  thin: 'Some gaps',
  enough: 'Enough to analyse',
}

/**
 * The evidence check (OPS-62): what the investigation had to work with and the
 * gaps found. These come from fixed rules over the uploads, not from the AI,
 * so they're shown apart from the model's own "Missing evidence".
 */
export function EvidenceCheckPanel({ check }: { check: EvidenceCheck }) {
  const counts = [
    `${check.parsed_files} parsed log file${check.parsed_files === 1 ? '' : 's'}`,
    `${check.error_groups} error group${check.error_groups === 1 ? '' : 's'}`,
    `${check.markers} timeline marker${check.markers === 1 ? '' : 's'}`,
  ]
  return (
    <section className="evidence-check" aria-label="Evidence check">
      <h3>
        Evidence check{' '}
        <span className={`badge badge--evidence-${check.level}`}>{LEVEL_LABELS[check.level]}</span>
      </h3>
      <p className="muted">
        Found by Incident Intelligence's rules from the uploads, not by the AI. {counts.join(' · ')}
        .
      </p>
      {check.gaps.length === 0 ? (
        <p className="muted">No gaps found.</p>
      ) : (
        <ul className="report__list">
          {check.gaps.map((gap, i) => (
            <li key={i}>
              {gap.description}
              {gap.how_to_get && <span className="muted"> — {gap.how_to_get}</span>}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
