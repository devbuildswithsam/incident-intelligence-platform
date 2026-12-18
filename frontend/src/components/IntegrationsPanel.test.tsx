import { render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { Integration } from '../types/mcp'
import { IntegrationsPanel } from './IntegrationsPanel'

function mockIntegrations(answer: Integration[] | Error | object) {
  const fetchMock = vi.fn(() =>
    answer instanceof Error
      ? Promise.reject(answer)
      : Promise.resolve(
          new Response(JSON.stringify(answer), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        ),
  )
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

const INTEGRATIONS: Integration[] = [
  {
    name: 'jira',
    mode: 'real',
    state: 'not_configured',
    detail: 'Real mode, but settings are missing: JIRA_API_TOKEN, JIRA_PROJECTS.',
    missing: ['JIRA_API_TOKEN', 'JIRA_PROJECTS'],
    operations: [],
  },
  {
    name: 'grafana',
    mode: 'mock',
    state: 'ok',
    detail: 'Mock Grafana (fictional data)',
    missing: [],
    operations: [{ name: 'query_metrics', description: 'Metrics around the incident' }],
  },
  {
    name: 'crm',
    mode: 'off',
    state: 'off',
    detail: 'Off: nothing is called. Set CRM_ADAPTER=mock or real.',
    missing: [],
    operations: [],
  },
]

describe('IntegrationsPanel', () => {
  it('shows each integration, its state and the missing setting names', async () => {
    const fetchMock = mockIntegrations(INTEGRATIONS)
    render(<IntegrationsPanel />)

    const jira = await screen.findByRole('generic', { name: 'Jira integration' })
    expect(within(jira).getByText('not configured')).toBeInTheDocument()
    expect(within(jira).getByText('JIRA_API_TOKEN', { selector: 'code' })).toBeInTheDocument()

    const grafana = screen.getByRole('generic', { name: 'Grafana integration' })
    expect(within(grafana).getByText('connected')).toBeInTheDocument()
    expect(within(grafana).getByText('query_metrics')).toBeInTheDocument()

    const crm = screen.getByRole('generic', { name: 'CRM integration' })
    expect(within(crm).getByText('off')).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith('/api/integrations', expect.anything())
  })

  it('shows an error when the request fails or the answer is not a list', async () => {
    mockIntegrations(new TypeError('Failed to fetch'))
    const { unmount } = render(<IntegrationsPanel />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Failed to fetch')
    unmount()

    mockIntegrations({ detail: 'Not Found' })
    render(<IntegrationsPanel />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Unexpected answer')
  })
})
