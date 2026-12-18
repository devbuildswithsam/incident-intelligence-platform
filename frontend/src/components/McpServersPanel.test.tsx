import { render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { McpServer } from '../types/mcp'
import { McpServersPanel } from './McpServersPanel'

function mockServers(servers: McpServer[] | Error | object) {
  const fetchMock = vi.fn(() =>
    servers instanceof Error
      ? Promise.reject(servers)
      : Promise.resolve(
          new Response(JSON.stringify(servers), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        ),
  )
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

const MONITORING: McpServer = {
  name: 'monitoring',
  transport: 'http',
  target: 'http://mcp-monitoring:8002/mcp',
  reachable: true,
  error: null,
  tools: [
    {
      name: 'open_alerts',
      description: 'Alerts that were firing.',
      read_only_hint: true,
      access: 'read',
      warning: null,
      offered: true,
    },
    {
      name: 'acknowledge_alert',
      description: '<b>Acknowledge</b> an alert.',
      read_only_hint: false,
      access: 'write',
      warning: null,
      offered: true,
    },
    {
      name: 'list_services',
      description: '',
      read_only_hint: true,
      access: 'not_allowed',
      warning: null,
      offered: true,
    },
  ],
}

describe('McpServersPanel', () => {
  it('shows each server, its tools and what Incident Intelligence allows', async () => {
    const fetchMock = mockServers([
      MONITORING,
      {
        name: 'down',
        transport: 'http',
        target: 'http://127.0.0.1:9/mcp',
        reachable: false,
        error: 'down: connection refused',
        tools: [],
      },
    ])

    render(<McpServersPanel />)

    expect(await screen.findByText('connected')).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith('/api/mcp/servers', expect.anything())
    const rows = screen.getAllByRole('row')
    expect(within(rows[1]).getByText('open_alerts')).toBeInTheDocument()
    expect(within(rows[1]).getByText('read')).toBeInTheDocument()
    expect(within(rows[2]).getByText('write (approval)')).toBeInTheDocument()
    expect(within(rows[3]).getByText('not allowed')).toBeInTheDocument()
    // A server's description is shown as text, never as HTML.
    expect(screen.getByText('<b>Acknowledge</b> an alert.')).toBeInTheDocument()
    expect(screen.getByText('unreachable')).toBeInTheDocument()
    expect(screen.getByText('down: connection refused')).toBeInTheDocument()
  })

  it('shows a warning when Incident Intelligence is stricter than the settings', async () => {
    mockServers([
      {
        ...MONITORING,
        tools: [
          {
            ...MONITORING.tools[1],
            warning: 'Listed as a read tool, but the server says it changes things.',
          },
        ],
      },
    ])

    render(<McpServersPanel />)

    expect(await screen.findByText(/server says it changes things/)).toBeInTheDocument()
  })

  it('explains how to add servers when none are configured', async () => {
    mockServers([])

    render(<McpServersPanel />)

    expect(await screen.findByText(/No MCP servers configured/)).toBeInTheDocument()
  })

  it('shows an error when the list cannot be loaded', async () => {
    mockServers(new TypeError('Failed to fetch'))

    render(<McpServersPanel />)

    expect(await screen.findByRole('alert')).toHaveTextContent('Failed to fetch')
  })

  it('shows an error when the answer is not a list', async () => {
    mockServers({ items: [] })

    render(<McpServersPanel />)

    expect(await screen.findByRole('alert')).toHaveTextContent('Unexpected answer')
  })
})
