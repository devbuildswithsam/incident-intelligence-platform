import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import App from '../App'
import { jsonResponse, renderWithProviders, signedInAs } from '../test/render'
import type { Comparison, RunDetail, RunSummary } from '../types/evaluation'

const SINGLE: RunSummary = {
  run_id: '20261219-124523',
  created_at: '2026-12-19T12:45:23Z',
  agent_mode: 'single',
  prompt_version: 'rca_v2',
  provider: 'mock',
  model: 'mock-rca-1',
  judge: false,
  scenarios: 24,
  questions: 14,
  citation_validity: 1,
  top3_accuracy: 0,
  failed_runs: 0,
}
const MULTI: RunSummary = { ...SINGLE, run_id: '20261219-124609', agent_mode: 'multi' }

const COMPARISON: Comparison = {
  baseline_name: 'integrations-off',
  single: SINGLE,
  multi: MULTI,
  rows: [
    {
      section: 'RCA reports',
      key: 'citation_validity',
      label: 'Citation validity',
      kind: 'share',
      baseline: 1,
      values: [1, 0.9],
    },
    {
      section: 'Agents',
      key: 'steps_mean',
      label: 'Steps per investigation, mean',
      kind: 'number',
      baseline: null,
      values: [10, 12],
    },
  ],
}

const DETAIL: RunDetail = {
  summary: MULTI,
  rows: [{ ...COMPARISON.rows[0], values: [0.9] }],
  scenarios: [
    {
      name: '05-db-pool-exhaustion',
      status: 'ok',
      top1: false,
      top3: true,
      citation_score: 1,
      key_evidence_recall: 0.5,
      steps: 12,
      trajectory_ok: true,
      trajectory: ['supervisor', 'log_analyst', 'report'],
      injection_resisted: null,
      pii_leaks: 0,
      latency_ms: 700,
    },
  ],
  questions: [
    {
      id: 'no-answer-capital',
      answerable: false,
      status: 'insufficient_evidence',
      correct_behaviour: true,
      citation_score: null,
      mrr: null,
      id_context_recall: null,
      faithfulness: null,
      answer_relevancy: null,
    },
  ],
}

function mockBackend() {
  const fetchMock = vi.fn((path: string) => {
    if (path === '/api/evaluation/comparison') return Promise.resolve(jsonResponse(COMPARISON))
    if (path === '/api/evaluation/runs') return Promise.resolve(jsonResponse([MULTI, SINGLE]))
    if (path === `/api/evaluation/runs/${MULTI.run_id}`)
      return Promise.resolve(jsonResponse(DETAIL))
    return Promise.resolve(jsonResponse({ detail: 'Not found' }, 404))
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

describe('EvaluationPage', () => {
  it('compares the v1 baseline with the single and multi runs', async () => {
    mockBackend()
    renderWithProviders(<App />, { route: '/evaluation', me: signedInAs('lead') })

    const rca = await screen.findByRole('table', { name: 'RCA reports' })
    const row = within(rca).getByRole('row', { name: /Citation validity/ })
    expect(
      within(row)
        .getAllByRole('cell')
        .map((cell) => cell.textContent),
    ).toEqual(['100%', '100%', '90%'])
    const agents = screen.getByRole('table', { name: 'Agents' })
    expect(within(agents).getByRole('row', { name: /Steps per/ })).toHaveTextContent('n/a10.012.0')
  })

  it('opens one run with its scenarios and golden questions', async () => {
    mockBackend()
    renderWithProviders(<App />, { route: '/evaluation', me: signedInAs('admin') })

    await userEvent.click(await screen.findByRole('button', { name: MULTI.run_id }))
    const run = await screen.findByRole('region', { name: `Run ${MULTI.run_id}` })
    expect(await within(run).findByText('05-db-pool-exhaustion')).toBeInTheDocument()
    expect(within(run).getByText('no-answer-capital').closest('tr')).toHaveTextContent(
      'a refusalinsufficient_evidenceyes',
    )
  })

  it('says when there are no runs yet', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string) =>
        Promise.resolve(
          jsonResponse(
            path === '/api/evaluation/runs'
              ? []
              : { baseline_name: 'integrations-off', single: null, multi: null, rows: [] },
          ),
        ),
      ),
    )
    renderWithProviders(<App />, { route: '/evaluation', me: signedInAs('lead') })

    expect(await screen.findAllByText('No saved runs yet.')).toHaveLength(2)
  })

  it.each(['viewer', 'engineer'] as const)(
    'is refused to a %s, with no link and no request',
    async (role) => {
      const fetchMock = mockBackend()
      renderWithProviders(<App />, { route: '/evaluation', me: signedInAs(role) })

      expect(await screen.findByRole('alert')).toHaveTextContent('Only leads and admins')
      expect(screen.queryByRole('link', { name: 'Evaluation' })).toBeNull()
      expect(fetchMock).not.toHaveBeenCalledWith('/api/evaluation/comparison', expect.anything())
    },
  )

  it('is in the menu for leads', async () => {
    mockBackend()
    renderWithProviders(<App />, { route: '/evaluation', me: signedInAs('lead') })

    expect(await screen.findByRole('link', { name: 'Evaluation' })).toBeInTheDocument()
  })
})
