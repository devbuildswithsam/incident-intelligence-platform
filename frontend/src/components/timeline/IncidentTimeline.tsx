import { useState, type ReactNode } from 'react'

import { useTimeline } from '../../hooks/useLogs'
import type { TimelineEvent, TimelineKind } from '../../types/logs'
import { parseLogEvidenceId, parseMarkerEvidenceId } from '../../utils/evidence'
import { formatTime } from '../../utils/format'

const KIND_LABELS: Record<TimelineKind, string> = {
  incident_started: 'Incident',
  incident_detected: 'Incident',
  incident_resolved: 'Incident',
  marker: 'Marker (added by an engineer)',
  change: 'Change found in the logs',
  error_first_seen: 'Errors start',
  error_last_seen: 'Errors stop',
}

/**
 * Key events in time order: the incident's own times, markers engineers
 * added, changes found in the logs, and when the top errors started and
 * stopped. Log line evidence opens in the entry viewer. With `onDeleteMarker`
 * (the Timeline tab), markers can also be deleted.
 */
export function IncidentTimeline(props: {
  incidentId: number
  fileNames: Map<number, string>
  onOpenEvidence: (evidenceId: string) => void
  onDeleteMarker?: (markerId: number) => Promise<unknown>
  heading?: ReactNode
}) {
  const timeline = useTimeline(props.incidentId)

  return (
    <section aria-labelledby="timeline-heading" className="side-panel">
      {props.heading ?? <h2 id="timeline-heading">Timeline</h2>}
      {timeline.isPending && <p role="status">Loading the timeline…</p>}
      {timeline.isError && (
        <div role="alert" className="panel panel--error">
          Could not load the timeline: {timeline.error.message}
        </div>
      )}
      {timeline.isSuccess && timeline.data.length === 0 && <p className="muted">No events yet.</p>}
      {timeline.isSuccess && timeline.data.length > 0 && (
        <ol className="timeline" aria-label="Incident timeline">
          {timeline.data.map((event, index) => (
            <li key={index} className={`timeline__item timeline__item--${event.kind}`}>
              <span className="muted">
                {formatTime(event.time)} · {KIND_LABELS[event.kind]}
              </span>
              <p className="timeline__summary">{event.title}</p>
              <EvidenceButtons
                ids={event.evidence_ids}
                fileNames={props.fileNames}
                onOpen={props.onOpenEvidence}
              />
              {event.kind === 'marker' && (
                <MarkerActions event={event} onDelete={props.onDeleteMarker} />
              )}
            </li>
          ))}
        </ol>
      )}
    </section>
  )
}

/** One button per log line ("app.log:47"). Group IDs are not lines, so not shown. */
function EvidenceButtons(props: {
  ids: string[]
  fileNames: Map<number, string>
  onOpen: (evidenceId: string) => void
}) {
  const lines = props.ids.flatMap((id) => {
    const ref = parseLogEvidenceId(id)
    return ref ? [{ id, ref }] : []
  })
  if (lines.length === 0) return null
  return (
    <p className="timeline__evidence">
      {lines.map(({ id, ref }) => (
        <button
          key={id}
          type="button"
          className="button--secondary button--small"
          title={id}
          onClick={() => props.onOpen(id)}
        >
          {props.fileNames.get(ref.fileId) ?? `file ${ref.fileId}`}:{ref.lineNo}
        </button>
      ))}
    </p>
  )
}

/** The marker's evidence ID (to cite it) and, if allowed, Delete with a confirmation step. */
function MarkerActions(props: {
  event: TimelineEvent
  onDelete?: (markerId: number) => Promise<unknown>
}) {
  const [confirming, setConfirming] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const evidenceId = props.event.evidence_ids.find((id) => parseMarkerEvidenceId(id) !== null)
  const markerId = parseMarkerEvidenceId(evidenceId)
  if (!evidenceId || markerId === null) return null

  const remove = async () => {
    try {
      await props.onDelete?.(markerId)
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Deleting failed')
      setConfirming(false)
    }
  }

  return (
    <p className="timeline__evidence">
      <code>{evidenceId}</code>
      {props.onDelete && !confirming && (
        <button
          type="button"
          className="button--secondary button--small"
          aria-label={`Delete marker ${evidenceId}`}
          onClick={() => setConfirming(true)}
        >
          Delete
        </button>
      )}
      {props.onDelete && confirming && (
        <>
          <button
            type="button"
            className="button--small button--danger"
            onClick={() => void remove()}
          >
            Confirm delete
          </button>
          <button
            type="button"
            className="button--secondary button--small"
            onClick={() => setConfirming(false)}
          >
            Keep
          </button>
        </>
      )}
      {error && (
        <span role="alert" className="form-error">
          {error}
        </span>
      )}
    </p>
  )
}
