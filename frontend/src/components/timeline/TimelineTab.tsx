import { Can } from '../../auth/Can'
import { useState } from 'react'
import { useSearchParams } from 'react-router'

import { useLogFiles } from '../../hooks/useLogs'
import { useDeleteMarker } from '../../hooks/useMarkers'
import type { TimelineMarker } from '../../types/logs'
import { IncidentTimeline } from './IncidentTimeline'
import { MarkerForm } from './MarkerForm'

/**
 * The incident's Timeline tab: every event in time order, and a form to add a
 * marker (a deployment, config change or other change an engineer knows about).
 * Log lines open in the Logs tab; markers can be deleted here.
 */
export function TimelineTab({ incidentId }: { incidentId: number }) {
  const [, setSearchParams] = useSearchParams()
  const files = useLogFiles(incidentId)
  const deleteMarker = useDeleteMarker(incidentId)
  const [adding, setAdding] = useState(false)
  const [added, setAdded] = useState<TimelineMarker | null>(null)

  const fileNames = new Map((files.data ?? []).map((f) => [f.id, f.original_name]))
  const openInLogs = (evidenceId: string) => setSearchParams({ tab: 'logs', ev: evidenceId })

  return (
    <div className="timeline-tab">
      <IncidentTimeline
        incidentId={incidentId}
        fileNames={fileNames}
        onOpenEvidence={openInLogs}
        onDeleteMarker={(markerId) => deleteMarker.mutateAsync(markerId)}
        heading={
          <div className="page-header">
            <h2 id="timeline-heading">Timeline</h2>
            <Can permission="incident:write">
              {!adding && (
                <button
                  type="button"
                  onClick={() => {
                    setAdded(null)
                    setAdding(true)
                  }}
                >
                  Add marker
                </button>
              )}
            </Can>
          </div>
        }
      />

      {adding && (
        <section aria-labelledby="marker-heading" className="panel">
          <h3 id="marker-heading">Add a marker</h3>
          <p className="muted">
            A change that may explain the incident, such as a deployment or a config change. The AI
            can cite it as evidence.
          </p>
          <MarkerForm
            incidentId={incidentId}
            onAdded={(marker) => {
              setAdded(marker)
              setAdding(false)
            }}
            onCancel={() => setAdding(false)}
          />
        </section>
      )}
      {added && (
        <p role="status" className="log-upload__done">
          Added “{added.title}” as <code>{added.evidence_id}</code>.
        </p>
      )}
    </div>
  )
}
