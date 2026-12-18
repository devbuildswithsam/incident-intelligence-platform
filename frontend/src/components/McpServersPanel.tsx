import { useEffect, useState } from 'react'

import { fetchMcpServers } from '../services/api'
import type { McpAccess, McpServer } from '../types/mcp'

// External MCP servers (OPS-70): which ones are configured, whether they
// answer, their tools and what Incident Intelligence allows for each. Tool descriptions
// come from the server: shown as plain text, never as HTML.

type State =
  | { kind: 'loading' }
  | { kind: 'success'; servers: McpServer[] }
  | { kind: 'error'; message: string }

const ACCESS: Record<McpAccess, { label: string; className: string; help: string }> = {
  read: {
    label: 'read',
    className: 'badge--ok',
    help: 'Incident Intelligence may call it (investigations, test calls)',
  },
  write: {
    label: 'write (approval)',
    className: 'badge--on-hold',
    help: 'Only called for a pending action an engineer approved',
  },
  not_allowed: {
    label: 'not allowed',
    className: 'badge--closed',
    help: 'Not in MCP_SERVERS: never called',
  },
}

async function load(signal?: AbortSignal): Promise<State> {
  try {
    const servers = await fetchMcpServers(signal)
    // An older backend (or a proxy page) can answer with something else.
    if (!Array.isArray(servers)) return { kind: 'error', message: 'Unexpected answer' }
    return { kind: 'success', servers }
  } catch (error) {
    return { kind: 'error', message: error instanceof Error ? error.message : 'Unknown error' }
  }
}

export function McpServersPanel() {
  const [state, setState] = useState<State>({ kind: 'loading' })

  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal).then((next) => {
      if (!controller.signal.aborted) setState(next)
    })
    return () => controller.abort()
  }, [])

  return (
    <section aria-labelledby="mcp-heading" className="mcp-servers">
      <h2 id="mcp-heading">External tools (MCP)</h2>
      {state.kind === 'loading' && <p className="muted">Asking the MCP servers…</p>}
      {state.kind === 'error' && (
        <p role="alert" className="panel panel--error">
          Couldn't load the MCP servers ({state.message}).
        </p>
      )}
      {state.kind === 'success' && state.servers.length === 0 && (
        <p className="muted">
          No MCP servers configured. Add them to <code>MCP_SERVERS</code> in <code>.env</code>.
        </p>
      )}
      {state.kind === 'success' &&
        state.servers.map((server) => (
          <div key={server.name} className="panel mcp-server">
            <h3>
              {server.name}{' '}
              <span className={`badge ${server.reachable ? 'badge--ok' : 'badge--bad'}`}>
                {server.reachable ? 'connected' : 'unreachable'}
              </span>
            </h3>
            <p className="muted">
              {server.transport === 'http' ? 'HTTP' : 'stdio'}: <code>{server.target}</code>
            </p>
            {server.error && <p className="mcp-server__error">{server.error}</p>}
            {server.tools.length > 0 && (
              <table className="mcp-tools">
                <thead>
                  <tr>
                    <th scope="col">Tool</th>
                    <th scope="col">Incident Intelligence allows</th>
                    <th scope="col">Description (from the server)</th>
                  </tr>
                </thead>
                <tbody>
                  {server.tools.map((tool) => {
                    const access = ACCESS[tool.access]
                    return (
                      <tr key={tool.name}>
                        <td>
                          <code>{tool.name}</code>
                        </td>
                        <td>
                          <span className={`badge ${access.className}`} title={access.help}>
                            {access.label}
                          </span>
                          {tool.warning && <p className="mcp-tools__warning">{tool.warning}</p>}
                        </td>
                        <td className="muted">{tool.description || '—'}</td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            )}
          </div>
        ))}
    </section>
  )
}
