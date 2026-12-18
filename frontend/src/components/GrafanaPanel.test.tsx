import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../App'
import { makeIncident } from '../test/fixtures'
import { jsonResponse, mockBackend, renderWithProviders } from '../test/render'
import type { Integration, McpToolCall } from '../types/mcp'

const GRAFANA_OK: Integration = {
  name: 'grafana',
  mode: 'real',
  state: 'ok',
  detail: 'Connected',
  missing: [],
  operations: [],
}

function call(id: number, tool: string, result: unknown, extra: Partial<McpToolCall> = {}) {
  return {
    id,
    evidence_id: `EV-TOOL-${id}`,
    created_at: '2026-12-05T10:00:00Z',
    transport: 'rest',
    server: 'grafana',
    tool,
    access: 'read',
    arguments: { service: 'Payment gateway' },
    status: 'succeeded',
    error: null,
    result: typeof result === 'string' ? result : JSON.stringify(result),
    truncated: false,
    duration_ms: 5,
    actor: 'engineer',
    investigation_id: null,
    action_id: null,
    ...extra,
  } satisfies McpToolCall
}

const CALLS: McpToolCall[] = [
  call(51, 'query_metrics', {
    panels: [
      {
        panel: 'Error rate',
        series: [
          {
            series: 'payment-gateway',
            points: 19,
            first: 0.2,
            last: 18,
            max: 18,
            mean: 9,
            max_at: '2026-11-28T10:05:00Z',
          },
        ],
      },
      { panel: 'Requests', error: 'datasource not found' },
    ],
  }),
  call(52, 'annotations', {
    annotations: [
      { time: '2026-11-28T09:57:00Z', tags: ['deployment'], text: 'DEP-3109: <i>2.4.0</i>' },
    ],
  }),
  call(53, 'alerts', null, { status: 'failed', error: 'Unreachable: timed out', result: null }),
]

function backend(integrations: Integration[]) {
  return mockBackend((url, init) => {
    if (url.pathname === '/api/incidents/1') return jsonResponse(makeIncident())
    if (url.pathname === '/api/integrations') return jsonResponse(integrations)
    if (url.pathname === '/api/incidents/1/integrations/grafana' && init.method === 'POST') {
      return jsonResponse(CALLS)
    }
    return jsonResponse([])
  })
}

afterEach(() => vi.unstubAllGlobals())

describe('Grafana on the incident page', () => {
  it('shows metrics, annotations and failed reads on request', async () => {
    backend([GRAFANA_OK])
    renderWithProviders(<App />, { route: '/incidents/1' })

    const panel = await screen.findByRole('region', { name: 'Monitoring (Grafana)' })
    await userEvent.click(within(panel).getByRole('button', { name: 'Check Grafana' }))

    const table = await within(panel).findByRole('table')
    expect(within(table).getByText('0.2 → 18')).toBeInTheDocument()
    expect(within(table).getByText('datasource not found')).toBeInTheDocument()
    expect(panel).toHaveTextContent('DEP-3109: <i>2.4.0</i>') // plain text, not HTML
    expect(panel).toHaveTextContent('Recorded as EV-TOOL-52')
    expect(within(panel).getByRole('alert')).toHaveTextContent('alerts failed: Unreachable')
  })

  it('is hidden when Grafana is off', async () => {
    backend([{ ...GRAFANA_OK, mode: 'off', state: 'off' }])
    renderWithProviders(<App />, { route: '/incidents/1' })
    await screen.findByRole('region', { name: 'Similar incidents' })
    expect(screen.queryByRole('region', { name: 'Monitoring (Grafana)' })).not.toBeInTheDocument()
  })
})
