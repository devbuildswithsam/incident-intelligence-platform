import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../App'
import { makeIncident } from '../test/fixtures'
import { jsonResponse, mockBackend, renderWithProviders } from '../test/render'
import type { Integration, JiraIssue, McpToolCall } from '../types/mcp'

const JIRA_OK: Integration = {
  name: 'jira',
  mode: 'mock',
  state: 'ok',
  detail: 'Mock Jira',
  missing: [],
  operations: [{ name: 'search_issues', description: 'Past issues' }],
}

const ISSUE: JiraIssue = {
  key: 'OPSDEMO-101',
  summary: 'Payment gateway: acquirer timeouts after pool reset',
  type: 'Bug',
  status: 'Done',
  resolution: 'Fixed',
  created: '2026-08-14T09:20:00+00:00',
  resolved: '2026-08-15T11:00:00+00:00',
  labels: ['payments'],
  components: ['Payment gateway'],
  description: 'Restoring acquirer.pool.max_connections=50 fixed it.',
  url: 'https://fictional-site.atlassian.net/browse/OPSDEMO-101',
}

function call(result: unknown, overrides: Partial<McpToolCall> = {}): McpToolCall {
  return {
    id: 41,
    evidence_id: 'EV-TOOL-41',
    created_at: '2026-12-05T10:00:00Z',
    transport: 'rest',
    server: 'jira',
    tool: 'search_issues',
    access: 'read',
    arguments: { system: 'Payment gateway' },
    status: 'succeeded',
    error: null,
    result: typeof result === 'string' ? result : JSON.stringify(result),
    truncated: false,
    duration_ms: 3,
    actor: 'engineer',
    investigation_id: null,
    action_id: null,
    ...overrides,
  }
}

function backend(integrations: Integration[], answer: () => Response) {
  return mockBackend((url, init) => {
    if (url.pathname === '/api/incidents/1') return jsonResponse(makeIncident())
    if (url.pathname === '/api/integrations') return jsonResponse(integrations)
    if (url.pathname === '/api/incidents/1/integrations/jira' && init.method === 'POST') {
      return answer()
    }
    return jsonResponse([])
  })
}

afterEach(() => vi.unstubAllGlobals())

describe('Related Jira issues on the incident page', () => {
  it('searches on request and lists the issues as plain text with safe links', async () => {
    const hostile = {
      ...ISSUE,
      key: 'OPSDEMO-102',
      url: 'javascript:alert(1)',
      summary: '<b>x</b>',
    }
    const fetchMock = backend([JIRA_OK], () =>
      jsonResponse([call({ search: {}, issues: [ISSUE, hostile] })]),
    )
    renderWithProviders(<App />, { route: '/incidents/1' })

    const panel = await screen.findByRole('region', { name: 'Related Jira issues' })
    expect(within(panel).queryByRole('listitem')).not.toBeInTheDocument() // nothing until asked
    await userEvent.click(within(panel).getByRole('button', { name: 'Search Jira' }))

    const link = await within(panel).findByRole('link', { name: 'OPSDEMO-101' })
    expect(link).toHaveAttribute('href', ISSUE.url)
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
    expect(panel).toHaveTextContent('Bug · Done · Fixed')
    expect(panel).toHaveTextContent('Recorded as EV-TOOL-41')
    // The hostile one: no link, the markup is text.
    expect(within(panel).queryByRole('link', { name: 'OPSDEMO-102' })).not.toBeInTheDocument()
    expect(within(panel).getByText('OPSDEMO-102')).toBeInTheDocument()
    expect(panel).toHaveTextContent('<b>x</b>')
    expect(
      fetchMock.mock.calls.some(
        ([input, init]) =>
          String(input).endsWith('/api/incidents/1/integrations/jira') && init?.method === 'POST',
      ),
    ).toBe(true)
  })

  it('shows a failed search and a shortened answer', async () => {
    let answer = call(null, { status: 'failed', error: 'Unreachable: timed out', result: null })
    backend([JIRA_OK], () => jsonResponse([answer]))
    renderWithProviders(<App />, { route: '/incidents/1' })

    const panel = await screen.findByRole('region', { name: 'Related Jira issues' })
    await userEvent.click(within(panel).getByRole('button', { name: 'Search Jira' }))
    expect(await within(panel).findByRole('alert')).toHaveTextContent('Unreachable: timed out')

    answer = call('{"issues": [{"key": "OPS…', { truncated: true })
    await userEvent.click(within(panel).getByRole('button', { name: 'Search again' }))
    expect(await within(panel).findByText(/"issues": \[/)).toBeInTheDocument()
  })

  it('is hidden when Jira is off', async () => {
    backend([{ ...JIRA_OK, mode: 'off', state: 'off' }], () => jsonResponse([]))
    renderWithProviders(<App />, { route: '/incidents/1' })

    await screen.findByRole('region', { name: 'Similar incidents' })
    expect(screen.queryByRole('region', { name: 'Related Jira issues' })).not.toBeInTheDocument()
  })
})
