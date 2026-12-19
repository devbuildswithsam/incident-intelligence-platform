import { Can } from '../auth/Can'
import { useState, type KeyboardEvent } from 'react'
import { Link, useSearchParams } from 'react-router'

import { AuditTimeline } from '../components/AuditTimeline'
import { CrmPanel } from '../components/CrmPanel'
import { GrafanaPanel } from '../components/GrafanaPanel'
import { PriorityBadge, StatusBadge } from '../components/IncidentBadges'
import { InvestigationsTab } from '../components/investigations/InvestigationsTab'
import { LoadError } from '../components/LoadError'
import { RelatedIssuesPanel } from '../components/RelatedIssuesPanel'
import { ResolutionPanel } from '../components/ResolutionPanel'
import { SimilarIncidentsPanel } from '../components/SimilarIncidentsPanel'
import { LogsTab } from '../components/logs/LogsTab'
import { TimelineTab } from '../components/timeline/TimelineTab'
import { useIncident, useIncidentAudit, useUpdateIncident } from '../hooks/useIncident'
import { useIncidentId } from '../hooks/useIncidentId'
import { STATUSES, type Incident, type Status } from '../types/incident'
import { formatTime } from '../utils/format'

export function IncidentDetailPage() {
  const id = useIncidentId()
  return id === null ? <LoadError error={null} /> : <IncidentDetail id={id} />
}

const TABS = [
  { id: 'overview', label: 'Overview' },
  { id: 'logs', label: 'Logs' },
  { id: 'timeline', label: 'Timeline' },
  { id: 'investigations', label: 'Investigations' },
] as const
type TabId = (typeof TABS)[number]['id']

/** The open tab is in the URL (?tab=logs), so a link can open a tab directly. */
function useTab(): [TabId, (tab: TabId) => void] {
  const [searchParams, setSearchParams] = useSearchParams()
  const tab = TABS.find((t) => t.id === searchParams.get('tab'))?.id ?? 'overview'
  // Switching tabs starts the new tab fresh: the old tab's URL values are dropped.
  const setTab = (next: TabId) => setSearchParams(next === 'overview' ? {} : { tab: next })
  return [tab, setTab]
}

const SOURCES: Record<string, string> = { grafana: 'Grafana' }

/** OPS-80: "Opened by a Grafana alert", with the alert's last known state. */
function TriggerNote({ incident }: { incident: Incident }) {
  if (!incident.trigger_source) return null
  const source = SOURCES[incident.trigger_source] ?? incident.trigger_source
  const resolved = incident.trigger_state === 'resolved'
  return (
    <p className="muted trigger-note">
      Opened by a {source} alert ·{' '}
      {resolved ? 'the alert has resolved (the status is yours to change)' : 'the alert is firing'}
      {incident.trigger_seen_at && <> · last notice {formatTime(incident.trigger_seen_at)}</>}
    </p>
  )
}

function IncidentDetail({ id }: { id: number }) {
  const incident = useIncident(id)
  const [tab, setTab] = useTab()

  if (incident.isPending) return <p role="status">Loading incident…</p>
  if (incident.isError) {
    return <LoadError error={incident.error} onRetry={() => void incident.refetch()} />
  }
  const data = incident.data

  return (
    <section>
      <p>
        <Link to="/incidents">← All incidents</Link>
      </p>
      <div className="page-header">
        <div>
          <p className="incident-ref muted">{data.external_ref}</p>
          <h1>{data.title}</h1>
          <p className="badges">
            <PriorityBadge priority={data.priority} /> <StatusBadge status={data.status} />
          </p>
          <TriggerNote incident={data} />
        </div>
        <Can permission="incident:write">
          <Link to={`/incidents/${id}/edit`} className="button-link">
            Edit
          </Link>
        </Can>
      </div>

      <Tabs current={tab} onChange={setTab} />

      <div role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`} className="tabpanel">
        {tab === 'overview' && <Overview incident={data} />}
        {tab === 'logs' && <LogsTab incidentId={id} />}
        {tab === 'timeline' && <TimelineTab incidentId={id} />}
        {tab === 'investigations' && <InvestigationsTab incidentId={id} />}
      </div>
    </section>
  )
}

/**
 * Tabs following the ARIA "tabs" pattern: screen readers announce them as
 * tabs, and the arrow keys move between them.
 */
function Tabs({ current, onChange }: { current: TabId; onChange: (tab: TabId) => void }) {
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return
    const index = TABS.findIndex((t) => t.id === current)
    const step = event.key === 'ArrowRight' ? 1 : -1
    const next = TABS[(index + step + TABS.length) % TABS.length]
    onChange(next.id)
    document.getElementById(`tab-${next.id}`)?.focus()
  }

  return (
    <div role="tablist" aria-label="Incident sections" className="tabs" onKeyDown={onKeyDown}>
      {TABS.map((t) => (
        <button
          key={t.id}
          type="button"
          role="tab"
          id={`tab-${t.id}`}
          aria-selected={t.id === current}
          aria-controls={`panel-${t.id}`}
          tabIndex={t.id === current ? 0 : -1}
          className="tab"
          onClick={() => onChange(t.id)}
        >
          {t.label}
        </button>
      ))}
    </div>
  )
}

function Overview({ incident }: { incident: Incident }) {
  const audit = useIncidentAudit(incident.id)

  return (
    <div className="overview">
      <div>
        <h2>Details</h2>
        <dl className="fields">
          <dt>Category</dt>
          <dd>{incident.category}</dd>
          <dt>Environment</dt>
          <dd>{incident.environment}</dd>
          <dt>Affected system</dt>
          <dd>{incident.affected_system}</dd>
          <dt>Started</dt>
          <dd>{formatTime(incident.started_at)}</dd>
          <dt>Detected</dt>
          <dd>{formatTime(incident.detected_at)}</dd>
          <dt>Resolved</dt>
          <dd>{formatTime(incident.resolved_at)}</dd>
          <dt>Created</dt>
          <dd>{formatTime(incident.created_at)}</dd>
          <dt>Last updated</dt>
          <dd>{formatTime(incident.updated_at)}</dd>
        </dl>

        <h2>Description</h2>
        {incident.description ? (
          <p className="description">{incident.description}</p>
        ) : (
          <p className="muted">No description.</p>
        )}

        <Can permission="incident:write">
          <StatusControl incident={incident} />
        </Can>

        <ResolutionPanel incidentId={incident.id} />
      </div>

      <div>
        <h2>History</h2>
        {audit.isPending && <p role="status">Loading history…</p>}
        {audit.isError && (
          <div role="alert" className="panel panel--error">
            Could not load the history: {audit.error.message}
          </div>
        )}
        {audit.isSuccess && <AuditTimeline events={audit.data} />}

        <SimilarIncidentsPanel incidentId={incident.id} />
        <RelatedIssuesPanel incidentId={incident.id} />
        <GrafanaPanel incidentId={incident.id} />
        <CrmPanel incidentId={incident.id} />
      </div>
    </div>
  )
}

/** Choose a new status and confirm with the button (a PATCH with only "status"). */
function StatusControl({ incident }: { incident: Incident }) {
  const update = useUpdateIncident(incident.id)
  const [status, setStatus] = useState<Status>(incident.status)

  return (
    <form
      className="status-control"
      onSubmit={(event) => {
        event.preventDefault()
        update.mutate({ status })
      }}
    >
      <label htmlFor="status-select">Status</label>
      <select
        id="status-select"
        value={status}
        onChange={(event) => setStatus(event.target.value as Status)}
      >
        {STATUSES.map((s) => (
          <option key={s}>{s}</option>
        ))}
      </select>
      <button type="submit" disabled={status === incident.status || update.isPending}>
        {update.isPending ? 'Saving…' : 'Change status'}
      </button>
      {update.isError && (
        <p role="alert" className="form-error">
          {update.error.message}
        </p>
      )}
    </form>
  )
}
