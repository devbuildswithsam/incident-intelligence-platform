import { useEffect, useState } from 'react'

import { IntegrationsPanel } from '../components/IntegrationsPanel'
import { McpServersPanel } from '../components/McpServersPanel'
import { fetchHealth, type HealthResponse } from '../services/api'

// The page is always in exactly one of these states. Modelling it as one
// value (instead of separate isLoading / error / data variables) makes
// impossible combinations, like "loading AND error", unrepresentable.
type State =
  | { kind: 'loading' }
  | { kind: 'success'; health: HealthResponse; checkedAt: Date }
  | { kind: 'error'; message: string }

function Badge({ ok, label }: { ok: boolean; label: string }) {
  return <span className={`badge ${ok ? 'badge--ok' : 'badge--bad'}`}>{label}</span>
}

/** Ask the backend for its health and turn the answer into the next page state. */
async function loadStatus(signal?: AbortSignal): Promise<State> {
  try {
    const health = await fetchHealth(signal)
    return { kind: 'success', health, checkedAt: new Date() }
  } catch (error) {
    return { kind: 'error', message: error instanceof Error ? error.message : 'Unknown error' }
  }
}

export function StatusPage() {
  // Starts as "loading" because the first check begins right away.
  const [state, setState] = useState<State>({ kind: 'loading' })

  // Check once when the page appears. State is only set when the answer
  // arrives (inside .then), which is what effects are for: syncing with an
  // external system. The AbortController cancels the request if the page
  // disappears first (React StrictMode does this once in development).
  useEffect(() => {
    const controller = new AbortController()
    void loadStatus(controller.signal).then((next) => {
      if (!controller.signal.aborted) setState(next)
    })
    return () => controller.abort()
  }, [])

  // Clicking Refresh is an event, so setting "loading" right away is fine here.
  const refresh = () => {
    setState({ kind: 'loading' })
    void loadStatus().then(setState)
  }

  return (
    <section className="narrow">
      <h1>System status</h1>

      {state.kind === 'loading' && <p role="status">Checking…</p>}

      {state.kind === 'error' && (
        <div role="alert" className="panel panel--error">
          <strong>Cannot reach the backend.</strong>
          <p>Is the API running? ({state.message})</p>
        </div>
      )}

      {state.kind === 'success' && (
        <dl className="panel">
          <dt>API</dt>
          <dd>
            <Badge ok label="ok" /> <span className="muted">v{state.health.version}</span>
          </dd>
          <dt>Database</dt>
          <dd>
            <Badge ok={state.health.database === 'ok'} label={state.health.database} />
          </dd>
          <dt>Overall</dt>
          <dd>
            <Badge ok={state.health.status === 'ok'} label={state.health.status} />
          </dd>
          <dt>Checked</dt>
          <dd className="muted">{state.checkedAt.toLocaleTimeString()}</dd>
        </dl>
      )}

      <button type="button" onClick={refresh} disabled={state.kind === 'loading'}>
        Refresh
      </button>

      {/* External MCP servers (OPS-70): only worth asking when the API answers. */}
      {state.kind === 'success' && <McpServersPanel />}
      {/* Jira, Grafana and the CRM (P7, ADR 0016). */}
      {state.kind === 'success' && <IntegrationsPanel />}
    </section>
  )
}
