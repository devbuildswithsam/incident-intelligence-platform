import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import App from '../App'
import { makeIncident } from '../test/fixtures'
import { jsonResponse, mockBackend, renderWithProviders, sentBodies } from '../test/render'
import type {
  Investigation,
  PromptFeedbackSummary,
  ReportFeedback,
  RootCause,
  ValidatedResolution,
} from '../types/investigation'

const CAUSE: RootCause = {
  id: 7,
  incident_id: 1,
  investigation_id: 1,
  report_index: 0,
  title: 'Connection pool too small',
  description: 'Pool of 10.',
  confidence: 'medium',
  source: 'ai',
  status: 'confirmed',
  evidence_ids: [],
  unsupported: false,
  status_note: 'Verified',
  status_changed_by: 'local-engineer',
  status_changed_at: '2026-11-28T11:00:00Z',
  created_by: 'incident-intelligence-ai',
  created_at: '2026-11-28T10:30:00Z',
}

const INVESTIGATION: Investigation = {
  id: 1,
  incident_id: 1,
  created_by: 'local-engineer',
  created_at: '2026-11-28T10:29:00Z',
  prompt_version: 'rca_v1',
  agent_mode: 'single',
  guardrails: [],
  provider: 'mock',
  model: 'mock-rca-1',
  evidence_hash: 'f'.repeat(64),
  evidence_chars: 100,
  evidence_truncated: false,
  retrieval: null,
  evidence_check: null,
  attempts: null,
  question: null,
  tool_calls: [],
  tool_evidence: null,
  job_id: 11,
  status: 'succeeded',
  error: null,
  steps: [],
  report: {
    id: 5,
    schema_version: '1',
    prompt_version: 'rca_v1',
    provider: 'mock',
    model: 'mock-rca-1',
    evidence_hash: 'f'.repeat(64),
    repaired: false,
    created_at: '2026-11-28T10:30:00Z',
    content: {
      summary: 'Pool exhaustion.',
      timeline: [],
      findings: [],
      suspected_causes: [],
      missing_evidence: [],
      recommended_checks: [],
    },
    citation_score: null,
    citation_check: null,
  },
  root_causes: [],
}

function mockFeedbackBackend() {
  let feedback: ReportFeedback[] = []
  let resolution: ValidatedResolution | null = null
  const summary = (): PromptFeedbackSummary[] =>
    feedback.length
      ? [
          {
            prompt_version: 'rca_v1',
            useful: feedback.filter((f) => f.rating === 'useful').length,
            partly: feedback.filter((f) => f.rating === 'partly').length,
            not_useful: feedback.filter((f) => f.rating === 'not_useful').length,
            total: feedback.length,
            useful_share: feedback.filter((f) => f.rating === 'useful').length / feedback.length,
          },
        ]
      : []
  return mockBackend((url, init) => {
    const path = url.pathname
    if (path === '/api/incidents/1') return jsonResponse(makeIncident())
    if (path === '/api/incidents/1/audit') return jsonResponse([])
    if (path === '/api/incidents/1/logs') return jsonResponse([])
    if (path === '/api/incidents/1/error-groups') return jsonResponse([])
    if (path === '/api/incidents/1/actions') return jsonResponse([])
    if (path === '/api/incidents/1/investigations') return jsonResponse([INVESTIGATION])
    if (path === '/api/incidents/1/root-causes') return jsonResponse([CAUSE])
    if (path === '/api/feedback/summary') return jsonResponse(summary())
    if (path === '/api/rca-reports/5/feedback') {
      if (init.method === 'POST') {
        const body = JSON.parse(String(init.body)) as Pick<ReportFeedback, 'rating' | 'comment'>
        const item: ReportFeedback = {
          ...body,
          id: feedback.length + 1,
          report_id: 5,
          incident_id: 1,
          schema_version: '1',
          prompt_version: 'rca_v1',
          model: 'mock-rca-1',
          created_by: 'local-engineer',
          created_at: '2026-11-28T12:00:00Z',
        }
        feedback = [...feedback, item]
        return jsonResponse(item, 201)
      }
      return jsonResponse(feedback)
    }
    if (path === '/api/incidents/1/resolution') {
      if (init.method === 'PUT') {
        const body = JSON.parse(String(init.body)) as Pick<
          ValidatedResolution,
          'text' | 'root_cause_id'
        >
        resolution = {
          ...body,
          id: 1,
          incident_id: 1,
          created_by: 'local-engineer',
          created_at: '2026-11-28T12:00:00Z',
          updated_by: 'local-engineer',
          updated_at: '2026-11-28T12:00:00Z',
        }
        return jsonResponse(resolution)
      }
      return jsonResponse(resolution)
    }
    return jsonResponse({ detail: `Not mocked: ${path}` }, 404)
  })
}

describe('Report feedback', () => {
  it('rates a report and shows it, and the summary by prompt version', async () => {
    const fetchMock = mockFeedbackBackend()
    renderWithProviders(<App />, { route: '/incidents/1?tab=investigations' })

    const form = await screen.findByRole('form', { name: 'Rate this report' })
    const send = within(form).getByRole('button', { name: 'Send feedback' })
    expect(send).toBeDisabled() // choose a rating first
    await userEvent.click(within(form).getByLabelText('Partly useful'))
    await userEvent.type(within(form).getByLabelText(/Comment/), 'Right area, wrong cause.')
    await userEvent.click(send)

    const list = await screen.findByRole('list', { name: 'Feedback on this report' })
    expect(within(list).getByText('Partly useful')).toBeInTheDocument()
    expect(within(list).getByText(/Right area, wrong cause./)).toBeInTheDocument()
    expect(sentBodies(fetchMock, 'POST')).toContainEqual({
      rating: 'partly',
      comment: 'Right area, wrong cause.',
    })

    await userEvent.click(await screen.findByText('Feedback by prompt version'))
    const row = screen.getByRole('row', { name: /rca_v1/ })
    expect(
      within(row)
        .getAllByRole('cell')
        .map((cell) => cell.textContent),
    ).toEqual(['0', '1', '0', '1', '0%'])
  })
})

describe('Validated resolution', () => {
  it('saves a resolution linked to a confirmed cause and shows it', async () => {
    const fetchMock = mockFeedbackBackend()
    renderWithProviders(<App />, { route: '/incidents/1' })

    expect(await screen.findByText('No validated resolution yet.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Add resolution' }))

    const form = screen.getByRole('form', { name: 'Validated resolution' })
    await userEvent.click(within(form).getByRole('button', { name: 'Save resolution' }))
    expect(await within(form).findByText(/at least 3 characters/)).toBeInTheDocument()

    await userEvent.type(within(form).getByLabelText('What fixed it?'), 'Raised the pool to 50.')
    await userEvent.selectOptions(
      within(form).getByLabelText(/Confirmed root cause/),
      'Connection pool too small',
    )
    await userEvent.click(within(form).getByRole('button', { name: 'Save resolution' }))

    expect(await screen.findByText('Raised the pool to 50.')).toBeInTheDocument()
    expect(screen.getByText('Fixed root cause: Connection pool too small')).toBeInTheDocument()
    await waitFor(() =>
      expect(sentBodies(fetchMock, 'PUT')).toEqual([
        { text: 'Raised the pool to 50.', root_cause_id: 7 },
      ]),
    )
    expect(screen.getByRole('button', { name: 'Edit resolution' })).toBeInTheDocument()
  })
})
