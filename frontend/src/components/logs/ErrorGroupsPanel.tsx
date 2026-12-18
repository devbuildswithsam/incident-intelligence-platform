import { useErrorGroups } from '../../hooks/useLogs'
import type { ErrorGroup } from '../../types/logs'
import { formatTime } from '../../utils/format'
import { LevelBadge } from './LogEntryViewer'

/**
 * The incident's error groups, most important first (spikes, then the most
 * frequent). Each sample button opens that line in the entry viewer.
 */
export function ErrorGroupsPanel(props: {
  incidentId: number
  onOpenEvidence: (evidenceId: string) => void
}) {
  const groups = useErrorGroups(props.incidentId)

  return (
    <section aria-labelledby="groups-heading" className="side-panel">
      <h2 id="groups-heading">Error groups</h2>
      {groups.isPending && <p role="status">Loading error groups…</p>}
      {groups.isError && (
        <div role="alert" className="panel panel--error">
          Could not load the error groups: {groups.error.message}
        </div>
      )}
      {groups.isSuccess && groups.data.length === 0 && (
        <p className="muted">No errors or warnings found in the logs.</p>
      )}
      {groups.isSuccess && groups.data.length > 0 && (
        <ol className="groups" aria-label="Error groups">
          {groups.data.map((group) => (
            <GroupItem key={group.id} group={group} onOpenEvidence={props.onOpenEvidence} />
          ))}
        </ol>
      )}
    </section>
  )
}

function GroupItem(props: { group: ErrorGroup; onOpenEvidence: (evidenceId: string) => void }) {
  const { group } = props
  return (
    <li className="groups__item">
      <p className="groups__meta">
        {group.is_spike && (
          <span
            className="badge badge--spike"
            title={`${group.count_during} during the incident, ${group.count_before} before`}
          >
            Spike
          </span>
        )}{' '}
        {group.level && <LevelBadge level={group.level} />}{' '}
        <span className="muted">{group.service ?? 'unknown service'}</span>
        <strong className="groups__count">×{group.count.toLocaleString()}</strong>
      </p>
      <p className="mono groups__template">{group.template}</p>
      <p className="muted groups__seen">
        First {formatTime(group.first_seen)} · last {formatTime(group.last_seen)}
      </p>
      {group.sample_evidence_ids.length > 0 && (
        <p className="groups__samples">
          {group.sample_evidence_ids.map((evidenceId, index) => (
            <button
              key={evidenceId}
              type="button"
              className="button--secondary button--small"
              title={evidenceId}
              onClick={() => props.onOpenEvidence(evidenceId)}
            >
              Sample {index + 1}
            </button>
          ))}
        </p>
      )}
    </li>
  )
}
