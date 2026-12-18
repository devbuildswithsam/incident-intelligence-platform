import { useEffect, useState } from 'react'

import { fetchIntegrations } from '../services/api'
import type { Integration, IntegrationState } from '../types/mcp'

// Jira, Grafana and the CRM (P7, ADR 0016): each one's mode (off / mock /
// real), whether it works and, in real mode, which settings are missing.
// Only setting *names* are ever shown, never their values.

type State =
  | { kind: 'loading' }
  | { kind: 'success'; integrations: Integration[] }
  | { kind: 'error'; message: string }

const STATES: Record<IntegrationState, { label: string; className: string }> = {
  ok: { label: 'connected', className: 'badge--ok' },
  unreachable: { label: 'unreachable', className: 'badge--bad' },
  not_configured: { label: 'not configured', className: 'badge--on-hold' },
  not_available: { label: 'not available yet', className: 'badge--closed' },
  off: { label: 'off', className: 'badge--closed' },
}

const LABELS: Record<string, string> = { jira: 'Jira', grafana: 'Grafana', crm: 'CRM' }

async function load(signal?: AbortSignal): Promise<State> {
  try {
    const integrations = await fetchIntegrations(signal)
    if (!Array.isArray(integrations)) return { kind: 'error', message: 'Unexpected answer' }
    return { kind: 'success', integrations }
  } catch (error) {
    return { kind: 'error', message: error instanceof Error ? error.message : 'Unknown error' }
  }
}

export function IntegrationsPanel() {
  const [state, setState] = useState<State>({ kind: 'loading' })

  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal).then((next) => {
      if (!controller.signal.aborted) setState(next)
    })
    return () => controller.abort()
  }, [])

  return (
    <section aria-labelledby="integrations-heading" className="mcp-servers">
      <h2 id="integrations-heading">Integrations</h2>
      {state.kind === 'loading' && <p className="muted">Checking the integrations…</p>}
      {state.kind === 'error' && (
        <p role="alert" className="panel panel--error">
          Couldn't load the integrations ({state.message}).
        </p>
      )}
      {state.kind === 'success' && state.integrations.length === 0 && (
        <p className="muted">No integrations on this server.</p>
      )}
      {state.kind === 'success' &&
        state.integrations.map((integration) => {
          const badge = STATES[integration.state] ?? STATES.off
          return (
            <div
              key={integration.name}
              className="panel mcp-server"
              aria-label={`${LABELS[integration.name] ?? integration.name} integration`}
            >
              <h3>
                {LABELS[integration.name] ?? integration.name}{' '}
                <span className={`badge ${badge.className}`}>{badge.label}</span>{' '}
                <span className="integration__mode muted">mode: {integration.mode}</span>
              </h3>
              {/* With missing settings, the list below says it better. */}
              {integration.detail && integration.missing.length === 0 && (
                <p className="muted">{integration.detail}</p>
              )}
              {integration.missing.length > 0 && (
                <p className="mcp-server__error">
                  Add to <code>.env</code>:{' '}
                  {integration.missing.map((name, index) => (
                    <span key={name}>
                      {index > 0 && ', '}
                      <code>{name}</code>
                    </span>
                  ))}
                </p>
              )}
              {integration.operations.length > 0 && (
                <ul className="integration-operations">
                  {integration.operations.map((operation) => (
                    <li key={operation.name}>
                      <code>{operation.name}</code>{' '}
                      <span className="muted">{operation.description}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )
        })}
    </section>
  )
}
