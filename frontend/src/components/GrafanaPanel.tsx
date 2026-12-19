import { Can } from '../auth/Can'
import { useIncidentReads, useIntegrations } from '../hooks/useIntegrations'
import type { McpToolCall } from '../types/mcp'
import { formatTime } from '../utils/format'

// "Monitoring (Grafana)" (OPS-79): the affected system's metrics, annotations
// (deployments) and alert changes around the incident's start, on request.
// Each read is recorded and citable (EV-TOOL-…), the same ones an
// investigation makes. Grafana's text is untrusted: plain text only.

interface Series {
  series: string
  points: number
  first?: number
  last?: number
  max?: number
  mean?: number
  max_at?: string
}
interface MetricsAnswer {
  panels: { panel: string; series?: Series[]; error?: string }[]
}
interface AnnotationsAnswer {
  annotations: { time: string; text: string; tags: string[] }[]
}
interface AlertsAnswer {
  changes: { time: string; alert: string; state: string | null; previous?: string | null }[]
}

function parse<T>(call: McpToolCall): T | null {
  if (!call.result) return null
  try {
    return JSON.parse(call.result) as T
  } catch {
    return null
  }
}

export function GrafanaPanel({ incidentId }: { incidentId: number }) {
  const integrations = useIntegrations()
  const check = useIncidentReads(incidentId, 'grafana')
  const grafana = Array.isArray(integrations.data)
    ? integrations.data.find((item) => item.name === 'grafana')
    : undefined
  if (!grafana || grafana.state !== 'ok') return null

  return (
    <section className="similar-incidents" aria-label="Monitoring (Grafana)">
      <h2>Monitoring (Grafana)</h2>
      <p className="muted">
        Metrics, deployments and alerts of the affected system around the incident’s start (
        {grafana.mode === 'mock' ? 'mock data' : 'your Grafana'}).
      </p>
      <Can permission="tool:call">
        <button
          type="button"
          className="button--secondary"
          onClick={() => check.mutate()}
          disabled={check.isPending}
        >
          {check.isPending ? 'Asking Grafana…' : check.data ? 'Check again' : 'Check Grafana'}
        </button>
      </Can>
      {check.isError && (
        <p role="alert" className="form-error">
          Couldn't ask Grafana: {check.error.message}
        </p>
      )}
      {check.data?.length === 0 && (
        <p className="muted">This incident has no affected system or start time to look up.</p>
      )}
      {check.data?.map((call) => (
        <GrafanaResult key={call.id} call={call} />
      ))}
    </section>
  )
}

function GrafanaResult({ call }: { call: McpToolCall }) {
  if (call.status !== 'succeeded') {
    return (
      <p role="alert" className="form-error">
        {call.tool} {call.status}: {call.error}
      </p>
    )
  }
  const label = <p className="muted">Recorded as {call.evidence_id}.</p>
  if (call.tool === 'query_metrics') {
    const answer = parse<MetricsAnswer>(call)
    if (!answer?.panels) return <Raw call={call} />
    return (
      <div>
        <h3>Metrics</h3>
        {label}
        <table className="mcp-tools">
          <thead>
            <tr>
              <th scope="col">Panel</th>
              <th scope="col">First → last</th>
              <th scope="col">Peak</th>
            </tr>
          </thead>
          <tbody>
            {answer.panels.flatMap((panel) =>
              panel.error
                ? [
                    <tr key={panel.panel}>
                      <td>{panel.panel}</td>
                      <td colSpan={2} className="muted">
                        {panel.error}
                      </td>
                    </tr>,
                  ]
                : (panel.series ?? []).map((series) => (
                    <tr key={`${panel.panel}-${series.series}`}>
                      <td>
                        {panel.panel} <span className="muted">{series.series}</span>
                      </td>
                      <td>
                        {series.first ?? '—'} → {series.last ?? '—'}
                      </td>
                      <td>
                        {series.max ?? '—'}{' '}
                        {series.max_at && (
                          <span className="muted">at {formatTime(series.max_at)}</span>
                        )}
                      </td>
                    </tr>
                  )),
            )}
          </tbody>
        </table>
      </div>
    )
  }
  if (call.tool === 'annotations') {
    const answer = parse<AnnotationsAnswer>(call)
    if (!answer?.annotations) return <Raw call={call} />
    return (
      <div>
        <h3>Annotations</h3>
        {label}
        {answer.annotations.length === 0 ? (
          <p className="muted">None in the window.</p>
        ) : (
          <ul className="report__list">
            {answer.annotations.map((note) => (
              <li key={`${note.time}-${note.text}`}>
                <span className="muted">{formatTime(note.time)}</span> {note.text}
              </li>
            ))}
          </ul>
        )}
      </div>
    )
  }
  if (call.tool === 'alerts') {
    const answer = parse<AlertsAnswer>(call)
    if (!answer?.changes) return <Raw call={call} />
    return (
      <div>
        <h3>Alerts</h3>
        {label}
        {answer.changes.length === 0 ? (
          <p className="muted">No alert changes in the window.</p>
        ) : (
          <ul className="report__list">
            {answer.changes.map((change, index) => (
              <li key={`${change.time}-${index}`}>
                <span className="muted">{formatTime(change.time)}</span> {change.alert}:{' '}
                {change.previous ? `${change.previous} → ` : ''}
                {change.state}
              </li>
            ))}
          </ul>
        )}
      </div>
    )
  }
  return <Raw call={call} />
}

function Raw({ call }: { call: McpToolCall }) {
  return (
    <div>
      <p className="muted">
        {call.tool}, recorded as {call.evidence_id}:
      </p>
      <pre className="code-block">{call.result}</pre>
    </div>
  )
}
