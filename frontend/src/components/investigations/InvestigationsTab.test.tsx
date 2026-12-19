import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import App from '../../App'
import { makeIncident, makeLogFile } from '../../test/fixtures'
import {
  jsonResponse,
  mockBackend,
  renderWithProviders,
  requestedUrls,
  sentBodies,
} from '../../test/render'
import type { McpToolCall } from '../../types/mcp'
import type {
  Attempt,
  EvidenceCheck,
  Investigation,
  JobStep,
  PendingAction,
  RcaReportRecord,
  Retrieval,
  RetrievedItem,
  RootCause,
} from '../../types/investigation'
import type { ErrorGroup } from '../../types/logs'

const THIN_CHECK: EvidenceCheck = {
  level: 'thin',
  parsed_files: 1,
  pending_files: [],
  failed_files: [],
  error_lines: 12,
  error_groups: 1,
  markers: 0,
  knowledge_documents: 4,
  gaps: [
    {
      kind: 'service_without_logs',
      description: 'No logs from order-api, which 12 warning/error line(s) name as the upstream.',
      how_to_get: "Add order-api's application logs from around the incident.",
    },
  ],
}

const ROUTE = '/incidents/1?tab=investigations'
const STEP_NAMES = ['collect', 'preprocess', 'analyse', 'validate', 'report']

function steps(done: number, failedAt?: number): JobStep[] {
  return STEP_NAMES.map((name, i) => ({
    position: i + 1,
    name,
    status: i < done ? 'succeeded' : i === failedAt ? 'failed' : i === done ? 'running' : 'pending',
    started_at: null,
    finished_at: null,
    message:
      name === 'validate' && i < done ? '2 of 3 citations valid; 1 of 2 claims unsupported.' : null,
  }))
}

const REPORT: RcaReportRecord = {
  id: 1,
  schema_version: '1',
  prompt_version: 'rca_v1',
  provider: 'mock',
  model: 'mock-rca-1',
  evidence_hash: 'f'.repeat(64),
  repaired: false,
  created_at: '2026-11-28T10:30:00Z',
  content: {
    summary: 'Card payments time out after the gateway deployment.',
    timeline: [],
    findings: [
      {
        statement: 'Timeouts start at 10:03.',
        evidence_ids: ['EV-LOG-3:47', 'EV-GRP-1-3f2a9c01b4de'],
      },
      { statement: 'The cache was flushed.', evidence_ids: ['EV-LOG-99:1'] },
    ],
    suspected_causes: [
      {
        title: 'Connection pool too small',
        explanation: 'Pool of 10 vs 300 requests.',
        confidence: 'medium',
        status: 'suspected',
        evidence_ids: ['EV-MRK-5'],
      },
    ],
    missing_evidence: [{ description: 'Database metrics', how_to_get: 'Export from Grafana' }],
    recommended_checks: [{ action: 'Check the pool settings.', reason: null, evidence_ids: [] }],
  },
  citation_score: 0.75,
  citation_check: {
    score: 0.75,
    total_citations: 4,
    valid_citations: 3,
    claims: 3,
    unsupported_claims: 1,
    items: [
      {
        section: 'findings',
        index: 0,
        valid_ids: ['EV-LOG-3:47', 'EV-GRP-1-3f2a9c01b4de'],
        invalid: [],
        supported: true,
      },
      {
        section: 'findings',
        index: 1,
        valid_ids: [],
        invalid: [{ evidence_id: 'EV-LOG-99:1', reason: "doesn't exist" }],
        supported: false,
      },
      {
        section: 'suspected_causes',
        index: 0,
        valid_ids: ['EV-MRK-5'],
        invalid: [],
        supported: true,
      },
      { section: 'recommended_checks', index: 0, valid_ids: [], invalid: [], supported: true },
    ],
  },
}

function makeCause(overrides: Partial<RootCause> = {}): RootCause {
  return {
    id: 7,
    incident_id: 1,
    investigation_id: 1,
    report_index: 0,
    title: 'Connection pool too small',
    description: 'Pool of 10 vs 300 requests.',
    confidence: 'medium',
    source: 'ai',
    status: 'suspected',
    evidence_ids: ['EV-MRK-5'],
    unsupported: false,
    status_note: null,
    status_changed_by: null,
    status_changed_at: null,
    created_by: 'incident-intelligence-ai',
    created_at: '2026-11-28T10:30:00Z',
    ...overrides,
  }
}

function makeInvestigation(overrides: Partial<Investigation> = {}): Investigation {
  return {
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
    evidence_chars: 1200,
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
    steps: steps(5),
    report: REPORT,
    root_causes: [makeCause()],
    ...overrides,
  }
}

function makeAction(overrides: Partial<PendingAction> = {}): PendingAction {
  return {
    id: 21,
    incident_id: 1,
    investigation_id: 1,
    type: 'work_note',
    target_system: 'itsm',
    payload: { text: 'Incident Intelligence analysis (draft)' },
    status: 'draft',
    created_by: 'incident-intelligence-ai',
    created_at: '2026-11-28T10:31:00Z',
    updated_at: '2026-11-28T10:31:00Z',
    approved_by: null,
    approved_at: null,
    rejected_by: null,
    rejected_at: null,
    rejection_note: null,
    executed_by: null,
    executed_at: null,
    executor: null,
    result: null,
    error: null,
    ...overrides,
  }
}

const SOP_PASSAGE: RetrievedItem = {
  evidence_id: 'EV-DOC-4#c1',
  kind: 'document',
  title: 'SOP-PAY-07: Payment gateway database connection pool exhaustion',
  where: 'Diagnosis',
  text: 'Check the pool metrics: active connections at the maximum means the pool is exhausted.',
  score: 0.34,
  document_id: 4,
  chunk_index: 1,
  incident_id: null,
  external_ref: null,
  has_resolution: false,
}

const PAST_INCIDENT: RetrievedItem = {
  evidence_id: 'EV-INC-10011',
  kind: 'incident',
  title: 'INC-10011: Payment gateway timeouts during evening peak',
  where: '',
  text: 'Confirmed root cause: pool too small',
  score: 1.03, // similarity + validated-resolution bonus: shown clamped to 1.00
  document_id: null,
  chunk_index: null,
  incident_id: 9,
  external_ref: 'INC-10011',
  has_resolution: true,
}

const RETRIEVAL: Retrieval = {
  knowledge_search: {
    status: 'ok',
    message: 'Found 1 passage(s).',
    query: 'Payment gateway timeouts',
    items: [SOP_PASSAGE],
    excluded: [],
  },
  similar_incidents: {
    status: 'ok',
    message: 'Found 1 similar incident(s).',
    query: null,
    items: [PAST_INCIDENT],
    excluded: [],
  },
  budget_chars: 3600,
  used_chars: 900,
  in_pack: ['EV-DOC-4#c1', 'EV-INC-10011'],
  left_out: [],
}

/** A report (prompt rca_v2) citing the SOP passage and the past incident. */
function makeKnowledgeInvestigation(retrieval: Retrieval = RETRIEVAL): Investigation {
  return makeInvestigation({
    prompt_version: 'rca_v2',
    retrieval,
    report: {
      ...REPORT,
      prompt_version: 'rca_v2',
      content: {
        ...REPORT.content,
        recommended_checks: [
          {
            action: 'Follow the pool exhaustion SOP.',
            reason: null,
            evidence_ids: ['EV-DOC-4#c1', 'EV-INC-10011'],
          },
        ],
      },
      citation_check: {
        ...REPORT.citation_check!,
        items: REPORT.citation_check!.items.map((item) =>
          item.section === 'recommended_checks'
            ? { ...item, valid_ids: ['EV-DOC-4#c1', 'EV-INC-10011'] }
            : item,
        ),
      },
    },
  })
}

const GROUP = {
  id: 1,
  incident_id: 1,
  evidence_id: 'EV-GRP-1-3f2a9c01b4de',
  template: 'Timeout calling card processor after <NUM>ms',
  count: 120,
  sample_evidence_ids: ['EV-LOG-3:52'],
} as unknown as ErrorGroup

function tool(name: string, access: 'read' | 'write', description = '') {
  return {
    name,
    description,
    read_only_hint: access === 'read',
    access,
    warning: null,
    offered: true,
  }
}

/**
 * A fake backend for incident 1. `investigations` is called for every GET of
 * the list (so a test can change the answer over time); actions follow the
 * calls made.
 */
function mockInvestigationBackend(options: {
  investigations: () => Investigation[]
  actions?: PendingAction[]
  onRequest?: (path: string, init: RequestInit) => Response | undefined
}) {
  let actions = options.actions ?? []
  return mockBackend((url, init) => {
    const path = url.pathname
    const custom = options.onRequest?.(path, init)
    if (custom) return custom
    if (path === '/api/incidents/1') return jsonResponse(makeIncident())
    if (path === '/api/incidents/1/logs') return jsonResponse([makeLogFile()])
    if (path === '/api/incidents/1/error-groups') return jsonResponse([GROUP])
    if (path === '/api/incidents/1/audit') return jsonResponse([])
    if (path === '/api/incidents/1/investigations') {
      if (init.method === 'POST') return jsonResponse(options.investigations()[0], 202)
      return jsonResponse(options.investigations())
    }
    if (path === '/api/incidents/1/actions' && init.method === 'POST') {
      // An engineer drafts one by hand (OPS-72).
      const body = JSON.parse(String(init.body)) as Pick<PendingAction, 'type' | 'payload'>
      const created = makeAction({ id: 30 + actions.length, ...body, target_system: 'mcp' })
      actions = [...actions, created]
      return jsonResponse(created, 201)
    }
    if (path === '/api/incidents/1/actions') return jsonResponse(actions)
    if (path === '/api/investigations/1/draft-actions') {
      actions = [
        makeAction(),
        makeAction({
          id: 22,
          type: 'jira_defect',
          target_system: 'jira',
          payload: { summary: '[INC-10025] Connection pool too small', description: 'Details' },
        }),
      ]
      return jsonResponse(actions, 201)
    }
    const match = /^\/api\/actions\/(\d+)(?:\/(approve|reject|execute))?$/.exec(path)
    if (match) {
      const id = Number(match[1])
      const verb = match[2]
      actions = actions.map((a) => {
        if (a.id !== id) return a
        if (verb === 'approve') return { ...a, status: 'approved', approved_by: 'local-engineer' }
        if (verb === 'execute') {
          return {
            ...a,
            status: 'executed',
            result:
              a.type === 'jira_defect'
                ? {
                    external_ref: 'OPSDEMO-42',
                    url: 'https://fictional-site.atlassian.net/browse/OPSDEMO-42',
                    message: 'Created OPSDEMO-42',
                  }
                : { external_ref: `MOCK-WN-${id}`, message: 'Mock' },
          }
        }
        if (verb === 'reject') return { ...a, status: 'rejected', rejected_by: 'local-engineer' }
        const body = JSON.parse(String(init.body)) as { payload: Record<string, unknown> }
        return { ...a, payload: body.payload }
      })
      return jsonResponse(actions.find((a) => a.id === id))
    }
    return jsonResponse({ detail: `Not mocked: ${path}` }, 404)
  })
}

describe('Investigations tab', () => {
  it('starts an investigation and follows its steps until the report is there', async () => {
    let calls = 0
    let started = false
    const fetchMock = mockInvestigationBackend({
      investigations: () => {
        if (!started) return []
        calls += 1
        return calls <= 2
          ? [
              makeInvestigation({
                status: 'running',
                steps: steps(2),
                report: null,
                root_causes: [],
              }),
            ]
          : [makeInvestigation()]
      },
      onRequest: (path, init) => {
        if (path === '/api/incidents/1/investigations' && init.method === 'POST') started = true
        return undefined
      },
    })
    renderWithProviders(<App />, { route: ROUTE })

    expect(await screen.findByText(/No investigations yet/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Investigate' }))

    const progress = await screen.findByRole('list', { name: 'Investigation steps' })
    expect(within(progress).getByText('Ask the AI model')).toBeInTheDocument()
    expect(within(progress).getByText('(running)')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Investigation running…' })).toBeDisabled()

    // Polling picks up the finished investigation.
    expect(
      await screen.findByText('Card payments time out after the gateway deployment.', undefined, {
        timeout: 4000,
      }),
    ).toBeInTheDocument()
    expect(
      requestedUrls(fetchMock).filter((u) => u.endsWith('/investigations')).length,
    ).toBeGreaterThan(2)
  })

  it('shows the report with evidence links, the model and unsupported claims', async () => {
    mockInvestigationBackend({ investigations: () => [makeInvestigation()] })
    renderWithProviders(<App />, { route: ROUTE })

    const report = await screen.findByRole('article', { name: 'RCA report' })
    expect(
      within(report).getByText(/Model mock-rca-1 \(mock\) · prompt rca_v1/),
    ).toBeInTheDocument()
    expect(within(report).getByText(/3 of 4 valid \(75%\)/)).toBeInTheDocument()
    expect(within(report).getByText(/1 claim without valid evidence/)).toBeInTheDocument()

    // A log line opens the log viewer at that line.
    const line = await within(report).findByRole('link', { name: 'pos-gateway.log:47' })
    expect(line).toHaveAttribute('href', '/incidents/1?tab=logs&ev=EV-LOG-3%3A47')
    // A group opens its first sample line.
    const group = await within(report).findByRole('link', { name: /error group \(120×\)/ })
    expect(group).toHaveAttribute('href', '/incidents/1?tab=logs&ev=EV-LOG-3%3A52')
    // A marker opens the Timeline tab.
    expect(within(report).getByRole('link', { name: 'marker 5' })).toHaveAttribute(
      'href',
      '/incidents/1?tab=timeline',
    )
    // The invalid ID is struck through with its reason, and the claim flagged.
    expect(within(report).getByText("(doesn't exist)")).toBeInTheDocument()
    expect(within(report).getAllByText('Unsupported')).toHaveLength(1)
    expect(within(report).getByText('Suspected')).toBeInTheDocument()
  })

  it('opens the cited SOP passage and links the cited past incident', async () => {
    mockInvestigationBackend({ investigations: () => [makeKnowledgeInvestigation()] })
    renderWithProviders(<App />, { route: ROUTE })

    const report = await screen.findByRole('article', { name: 'RCA report' })
    const checks = within(report)
      .getByText('Follow the pool exhaustion SOP.')
      .closest('li') as HTMLElement
    // EV-INC opens the past incident's page.
    expect(within(checks).getByRole('link', { name: 'INC-10011' })).toHaveAttribute(
      'href',
      '/incidents/9',
    )
    // EV-DOC opens the passage the model was shown.
    await userEvent.click(within(checks).getByRole('button', { name: /SOP-PAY-07.*Diagnosis/ }))
    const panel = screen.getByRole('dialog', { name: 'Passage EV-DOC-4#c1' })
    expect(within(panel).getByText(/active connections at the maximum/)).toBeInTheDocument()
    expect(within(panel).getByText(/document 4, chunk 1/)).toBeInTheDocument()
    await userEvent.click(within(panel).getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()

    // The "similar incidents and knowledge" section lists both.
    const used = within(report).getByRole('region', { name: 'Similar incidents and knowledge' })
    expect(
      within(used).getByRole('link', { name: /INC-10011: Payment gateway timeouts/ }),
    ).toHaveAttribute('href', '/incidents/9')
    expect(
      within(used).getByText(/score 1\.00 · includes a bonus for a validated resolution/),
    ).toBeInTheDocument()
    expect(used).not.toHaveTextContent('1.03')
    await userEvent.click(within(used).getByRole('button', { name: /SOP-PAY-07/ }))
    expect(screen.getByRole('dialog', { name: 'Passage EV-DOC-4#c1' })).toBeInTheDocument()
  })

  it('opens the external tool result the report cites (OPS-71)', async () => {
    const call: McpToolCall = {
      id: 3,
      evidence_id: 'EV-TOOL-3',
      created_at: '2026-11-28T10:29:30Z',
      transport: 'mcp',
      server: 'monitoring',
      tool: 'recent_deployments',
      access: 'read',
      arguments: { service: 'Payment gateway', hours: 48 },
      status: 'succeeded',
      error: null,
      result: '{"deployments": [{"version": "2.4.0", "previous_version": "2.3.7"}]}',
      truncated: false,
      duration_ms: 42,
      actor: 'incident-intelligence-ai',
      investigation_id: 1,
      action_id: null,
    }
    const failed: McpToolCall = {
      ...call,
      id: 4,
      evidence_id: 'EV-TOOL-4',
      tool: 'open_alerts',
      status: 'failed',
      error: 'Unreachable: monitoring timed out',
      result: null,
    }
    const investigation = makeInvestigation({
      tool_calls: [call, failed],
      tool_evidence: { budget_chars: 3000, used_chars: 400, in_pack: ['EV-TOOL-3'], left_out: [] },
      report: {
        ...REPORT,
        content: {
          ...REPORT.content,
          findings: [
            { statement: 'Payment gateway 2.4.0 went out at 09:57.', evidence_ids: ['EV-TOOL-3'] },
          ],
        },
        citation_check: {
          ...REPORT.citation_check!,
          items: [
            {
              section: 'findings',
              index: 0,
              valid_ids: ['EV-TOOL-3'],
              invalid: [],
              supported: true,
            },
          ],
        },
      },
    })
    mockInvestigationBackend({ investigations: () => [investigation] })
    renderWithProviders(<App />, { route: ROUTE })

    const report = await screen.findByRole('article', { name: 'RCA report' })
    const finding = within(report)
      .getByText(/2\.4\.0 went out/)
      .closest('li') as HTMLElement
    await userEvent.click(
      within(finding).getByRole('button', { name: 'monitoring · recent_deployments' }),
    )
    const panel = screen.getByRole('dialog', { name: 'Tool result EV-TOOL-3' })
    expect(within(panel).getByText(/"previous_version": "2\.3\.7"/)).toBeInTheDocument()
    expect(within(panel).getByText(/"service": "Payment gateway"/)).toBeInTheDocument()
    await userEvent.click(within(panel).getByRole('button', { name: 'Close' }))

    const tools = within(report).getByRole('region', { name: 'External tools' })
    expect(within(tools).getByText(/EV-TOOL-3 · succeeded · shown to the AI/)).toBeInTheDocument()
    expect(within(tools).getByText('Unreachable: monitoring timed out')).toBeInTheDocument()
    // A failed call has no answer to open.
    expect(within(tools).queryByRole('button', { name: /open_alerts/ })).not.toBeInTheDocument()
  })

  it('says when the knowledge search found nothing or was skipped', async () => {
    const empty: Retrieval = {
      ...RETRIEVAL,
      knowledge_search: {
        status: 'skipped',
        message: 'Skipped: the knowledge search failed (embedder down).',
        query: null,
        items: [],
        excluded: [],
      },
      similar_incidents: {
        status: 'none_found',
        message: 'None found: no other incident is similar enough.',
        query: null,
        items: [],
        excluded: [],
      },
      in_pack: [],
    }
    mockInvestigationBackend({ investigations: () => [makeKnowledgeInvestigation(empty)] })
    renderWithProviders(<App />, { route: ROUTE })

    const used = await screen.findByRole('region', { name: 'Similar incidents and knowledge' })
    expect(within(used).getByText(/Skipped: the knowledge search failed/)).toBeInTheDocument()
    expect(within(used).getByText(/None found: no other incident/)).toBeInTheDocument()
    // Citations of items the model wasn't shown stay plain text.
    const report = screen.getByRole('article', { name: 'RCA report' })
    expect(within(report).getByText('EV-INC-10011')).toBeInTheDocument()
  })

  it('shows skipped steps with their reason and the evidence check gaps (OPS-62)', async () => {
    const skipped: JobStep = {
      position: 2,
      name: 'search_knowledge',
      status: 'skipped',
      started_at: null,
      finished_at: null,
      message: 'Skipped: the knowledge base has no ready documents.',
    }
    mockInvestigationBackend({
      investigations: () => [
        makeInvestigation({ steps: [...steps(5), skipped], evidence_check: THIN_CHECK }),
      ],
    })
    renderWithProviders(<App />, { route: ROUTE })

    const report = await screen.findByRole('article', { name: 'RCA report' })
    const check = within(report).getByRole('region', { name: 'Evidence check' })
    expect(within(check).getByText('Some gaps')).toBeInTheDocument()
    expect(within(check).getByText(/not by the AI/)).toBeInTheDocument()
    expect(within(check).getByText(/No logs from order-api/)).toBeInTheDocument()

    await userEvent.click(screen.getByText(/How it ran/))
    const list = screen.getByRole('list', { name: 'Investigation steps' })
    expect(within(list).getByText('Search the knowledge base')).toBeInTheDocument()
    expect(within(list).getByText('(skipped)')).toBeInTheDocument()
    expect(
      within(list).getByText('Skipped: the knowledge base has no ready documents.'),
    ).toBeInTheDocument()
  })

  it('shows which agent ran each step and the tools it may use (IIAPP-10)', async () => {
    const agentSteps: JobStep[] = [
      'supervisor',
      'log_analyst',
      'rca_writer',
      'critic',
      'report',
    ].map((name, i) => ({
      position: i + 1,
      name,
      status: 'succeeded',
      started_at: null,
      finished_at: null,
      message: name === 'supervisor' ? 'Next: log_analyst.' : null,
    }))
    mockInvestigationBackend({
      investigations: () => [makeInvestigation({ agent_mode: 'multi', steps: agentSteps })],
    })
    renderWithProviders(<App />, { route: ROUTE })

    await screen.findByRole('article', { name: 'RCA report' })
    await userEvent.click(screen.getByText(/How it ran/))
    const list = screen.getByRole('list', { name: 'Investigation steps' })
    const analyst = within(list).getByText('Read the logs and check the evidence').closest('li')
    expect(analyst).toHaveTextContent('Log analyst')
    expect(
      within(list).getByText('Review the report and its citations').closest('li'),
    ).toHaveTextContent('Critic')
    const tools = screen.getByRole('list', { name: 'Agents and their tools' })
    expect(within(tools).getByText('Log analyst').closest('li')).toHaveTextContent(
      'logs, asking the engineer',
    )
    expect(within(tools).getAllByRole('listitem')).toHaveLength(4) // supervisor, analyst, writer, critic
  })

  it('shows model output as text, never as HTML (IIAPP-10)', async () => {
    mockInvestigationBackend({
      investigations: () => [
        makeInvestigation({
          report: {
            ...REPORT,
            content: { ...REPORT.content, summary: '<img src=x onerror="alert(1)"><b>bold</b>' },
          },
        }),
      ],
    })
    const { container } = renderWithProviders(<App />, { route: ROUTE })

    expect(await screen.findByText('<img src=x onerror="alert(1)"><b>bold</b>')).toBeInTheDocument()
    expect(container.querySelector('img[src="x"]')).toBeNull()
    expect(container.querySelector('b')).toBeNull()
  })

  it('shows the single agent steps without agent names', async () => {
    mockInvestigationBackend({ investigations: () => [makeInvestigation()] })
    renderWithProviders(<App />, { route: ROUTE })

    await screen.findByRole('article', { name: 'RCA report' })
    await userEvent.click(screen.getByText(/How it ran/))
    expect(screen.queryByRole('list', { name: 'Agents and their tools' })).toBeNull()
  })

  it('shows both attempts when a weak report got a second pass (OPS-63)', async () => {
    const first: Attempt = {
      number: 1,
      provider: 'mock',
      model: 'mock-rca-1',
      citation_score: 0.5,
      claims: 4,
      unsupported_claims: 2,
      kept: false,
      extra_lines: null,
      error: null,
      report: {
        ...REPORT.content,
        summary: 'First try: the connection pool shrank.',
        suspected_causes: [
          {
            title: 'Connection pool shrank',
            explanation: 'A config reload set the pool to 5.',
            confidence: 'medium',
            status: 'suspected',
            evidence_ids: [],
          },
        ],
      },
      citation_check: null,
    }
    const second: Attempt = {
      ...first,
      number: 2,
      citation_score: 1,
      unsupported_claims: 0,
      kept: true,
      extra_lines: 3,
      report: null,
    }
    mockInvestigationBackend({
      investigations: () => [makeInvestigation({ attempts: [first, second] })],
    })
    renderWithProviders(<App />, { route: ROUTE })

    const report = await screen.findByRole('article', { name: 'RCA report' })
    const panel = within(report).getByRole('region', { name: 'Second pass' })
    expect(
      within(panel).getByText(
        /The first report was weak \(citation score 50%, 2 unsupported claims\)/,
      ),
    ).toHaveTextContent('added 3 more log lines')
    expect(within(panel).getByText(/Attempt 1: citation score 50%/)).toHaveTextContent('not kept')
    expect(within(panel).getByText(/Attempt 2: citation score 100%/)).toHaveTextContent(
      'kept: this report',
    )
    await userEvent.click(within(panel).getByText('Read attempt 1 (not kept)'))
    expect(within(panel).getByText('First try: the connection pool shrank.')).toBeVisible()
    expect(within(panel).getByText('Connection pool shrank')).toBeInTheDocument()
  })

  it('asks the engineer and continues with the answer (OPS-64)', async () => {
    const waitingStep: JobStep = {
      position: 3,
      name: 'ask_engineer',
      status: 'waiting',
      started_at: '2026-11-28T10:29:01Z',
      finished_at: null,
      message: 'Waiting for an answer: The evidence has gaps.',
    }
    const waiting = makeInvestigation({
      status: 'waiting',
      report: null,
      root_causes: [],
      steps: [...steps(2), waitingStep],
      question: {
        step: 'ask_engineer',
        question: 'The evidence has gaps: No logs from order-api. Upload or continue?',
        options: [
          { id: 'uploaded', label: "I've uploaded more: check the evidence again" },
          { id: 'continue', label: 'Continue without it' },
        ],
        default: 'continue',
        asked_at: '2026-11-28T10:29:01Z',
        deadline: '2026-11-28T11:29:01Z',
      },
    })
    let answered: string | null = null
    mockInvestigationBackend({
      investigations: () => [answered ? makeInvestigation() : waiting],
      onRequest: (path, init) => {
        if (path === '/api/investigations/1/answer' && init.method === 'POST') {
          answered = (JSON.parse(String(init.body)) as { option: string }).option
          return jsonResponse(makeInvestigation())
        }
        return undefined
      },
    })
    renderWithProviders(<App />, { route: ROUTE })

    const panel = await screen.findByRole('region', { name: 'Waiting for you' })
    expect(within(panel).getByText(/No logs from order-api/)).toBeInTheDocument()
    expect(
      within(panel).getByText(/Incident Intelligence chooses “Continue without it”/),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Waiting for your answer…' })).toBeDisabled()
    const list = screen.getByRole('list', { name: 'Investigation steps' })
    expect(within(list).getByText('Ask you about gaps in the evidence')).toBeInTheDocument()
    expect(within(list).getByText('(waiting)')).toBeInTheDocument()

    await userEvent.click(within(panel).getByRole('button', { name: 'Continue without it' }))

    await screen.findByRole('article', { name: 'RCA report' })
    expect(answered).toBe('continue')
    expect(screen.queryByRole('region', { name: 'Waiting for you' })).not.toBeInTheDocument()
  })

  it('shows a report written without the AI when there was nothing to analyse', async () => {
    const none: EvidenceCheck = {
      ...THIN_CHECK,
      level: 'none',
      parsed_files: 0,
      error_lines: 0,
      error_groups: 0,
      gaps: [
        {
          kind: 'no_logs',
          description: 'No parsed log files: there is nothing to analyse yet.',
          how_to_get: 'Upload the logs of Retail POS from around the time the incident started.',
        },
      ],
    }
    mockInvestigationBackend({
      investigations: () => [
        makeInvestigation({
          provider: null,
          model: null,
          evidence_check: none,
          root_causes: [],
          report: {
            ...REPORT,
            provider: 'incident-intelligence',
            model: 'evidence-check',
            citation_score: null,
            citation_check: null,
            content: {
              summary: 'Not enough evidence to analyse yet.',
              timeline: [],
              findings: [],
              suspected_causes: [],
              missing_evidence: [],
              recommended_checks: [],
            },
          },
        }),
      ],
    })
    renderWithProviders(<App />, { route: ROUTE })

    const report = await screen.findByRole('article', { name: 'RCA report' })
    expect(within(report).getByText(/No AI model was called/)).toBeInTheDocument()
    expect(within(report).queryByText(/Citations:/)).not.toBeInTheDocument()
    expect(within(report).getByText('Nothing to analyse')).toBeInTheDocument()
    expect(within(report).getByText(/Upload the logs of Retail POS/)).toBeInTheDocument()
    expect(within(report).getByText('No suspected causes.')).toBeInTheDocument()
  })

  it('confirms a cause only with a note', async () => {
    let cause = makeCause()
    const fetchMock = mockInvestigationBackend({
      investigations: () => [makeInvestigation({ root_causes: [cause] })],
      onRequest: (path, init) => {
        if (path === '/api/root-causes/7/status' && init.method === 'PATCH') {
          const body = JSON.parse(String(init.body)) as { status: 'confirmed'; note: string }
          cause = makeCause({
            status: body.status,
            status_note: body.note,
            status_changed_by: 'local-engineer',
          })
          return jsonResponse(cause)
        }
        return undefined
      },
    })
    renderWithProviders(<App />, { route: ROUTE })

    const form = await screen.findByRole('form', {
      name: 'Change the status of Connection pool too small',
    })
    await userEvent.selectOptions(within(form).getByLabelText('New status'), 'confirmed')
    await userEvent.click(within(form).getByRole('button', { name: 'Change status' }))
    expect(await within(form).findByText(/needs a note/)).toBeInTheDocument()
    expect(sentBodies(fetchMock, 'PATCH')).toEqual([])

    await userEvent.type(within(form).getByLabelText(/Note/), 'Pool size 10 confirmed in config.')
    await userEvent.click(within(form).getByRole('button', { name: 'Change status' }))

    await waitFor(() =>
      expect(sentBodies(fetchMock, 'PATCH')).toEqual([
        { status: 'confirmed', note: 'Pool size 10 confirmed in config.' },
      ]),
    )
    expect(await screen.findByText('Confirmed')).toBeInTheDocument()
    expect(screen.getByText(/“Pool size 10 confirmed in config.”/)).toBeInTheDocument()
  })

  it('drafts, edits, approves and sends a work note', async () => {
    const fetchMock = mockInvestigationBackend({ investigations: () => [makeInvestigation()] })
    renderWithProviders(<App />, { route: ROUTE })

    await userEvent.click(
      await screen.findByRole('button', { name: 'Draft a work note and a defect' }),
    )
    const note = await screen.findByRole('listitem', { name: 'Work note #21' })
    expect(within(note).getByText('Draft')).toBeInTheDocument()
    expect(screen.getByRole('listitem', { name: 'Jira defect #22' })).toBeInTheDocument()
    // A draft can't be sent: there's no Send button until it's approved.
    expect(within(note).queryByRole('button', { name: 'Send' })).not.toBeInTheDocument()

    await userEvent.click(within(note).getByRole('button', { name: 'Edit' }))
    const text = within(note).getByLabelText('Work note')
    await userEvent.clear(text)
    await userEvent.type(text, 'Pool raised to 50.')
    await userEvent.click(within(note).getByRole('button', { name: 'Save draft' }))
    expect(await within(note).findByText('Pool raised to 50.')).toBeInTheDocument()

    await userEvent.click(within(note).getByRole('button', { name: 'Approve' }))
    await userEvent.click(await within(note).findByRole('button', { name: 'Send' }))
    expect(await within(note).findByText('MOCK-WN-21')).toBeInTheDocument()

    const posted = requestedUrls(fetchMock).filter((u) => u.startsWith('/api/actions/21'))
    expect(posted).toEqual([
      '/api/actions/21',
      '/api/actions/21/approve',
      '/api/actions/21/execute',
    ])
    expect(sentBodies(fetchMock, 'PATCH')).toEqual([{ payload: { text: 'Pool raised to 50.' } }])

    // An approved defect sent to Jira links to the created issue (OPS-77).
    const defect = screen.getByRole('listitem', { name: 'Jira defect #22' })
    await userEvent.click(within(defect).getByRole('button', { name: 'Approve' }))
    await userEvent.click(await within(defect).findByRole('button', { name: 'Send' }))
    const link = await within(defect).findByRole('link', { name: 'OPSDEMO-42' })
    expect(link).toHaveAttribute('href', 'https://fictional-site.atlassian.net/browse/OPSDEMO-42')
  })

  it('drafts an external tool action that is sent only after approval (OPS-72)', async () => {
    const fetchMock = mockInvestigationBackend({
      investigations: () => [], // no investigation needed to draft one by hand
      onRequest: (path) =>
        path === '/api/mcp/servers'
          ? jsonResponse([
              {
                name: 'monitoring',
                transport: 'http',
                target: 'http://mcp-monitoring:8002/mcp',
                reachable: true,
                error: null,
                tools: [
                  tool('open_alerts', 'read'),
                  tool('acknowledge_alert', 'write', 'Acknowledge an open alert.'),
                ],
              },
            ])
          : undefined,
    })
    renderWithProviders(<App />, { route: ROUTE })

    await userEvent.click(
      await screen.findByRole('button', { name: 'Draft an external tool action' }),
    )
    expect(screen.queryByRole('button', { name: /Draft a work note/ })).not.toBeInTheDocument()
    const form = await screen.findByRole('form', { name: 'Draft an external tool action' })
    const select = within(form).getByLabelText('Write tool')
    // Only write tools are offered: read tools need no approval.
    expect(
      within(select)
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['Choose…', 'monitoring · acknowledge_alert'])
    await userEvent.selectOptions(select, 'monitoring/acknowledge_alert')
    expect(within(form).getByText('Acknowledge an open alert.')).toBeInTheDocument()
    const args = within(form).getByLabelText('Arguments (JSON)')
    await userEvent.clear(args)
    await userEvent.type(args, 'not json')
    await userEvent.click(within(form).getByRole('button', { name: 'Draft (needs approval)' }))
    expect(await within(form).findByText('Give the arguments as a JSON object')).toBeInTheDocument()

    await userEvent.clear(args)
    await userEvent.type(args, '{{"alert_id": "ALR-2012"}')
    await userEvent.type(within(form).getByLabelText('Why (optional)'), 'Rollback started')
    await userEvent.click(within(form).getByRole('button', { name: 'Draft (needs approval)' }))

    const action = await screen.findByRole('listitem', { name: 'External tool (write) #30' })
    expect(within(action).getByText('monitoring · acknowledge_alert')).toBeInTheDocument()
    expect(within(action).queryByRole('button', { name: 'Send' })).not.toBeInTheDocument()
    expect(sentBodies(fetchMock, 'POST')).toContainEqual({
      type: 'mcp_tool',
      payload: {
        server: 'monitoring',
        tool: 'acknowledge_alert',
        arguments: { alert_id: 'ALR-2012' },
        reason: 'Rollback started',
      },
    })

    await userEvent.click(within(action).getByRole('button', { name: 'Approve' }))
    await userEvent.click(await within(action).findByRole('button', { name: 'Send' }))
    expect(await within(action).findByText('Executed')).toBeInTheDocument()
  })

  it('rejects a draft with a note', async () => {
    const fetchMock = mockInvestigationBackend({
      investigations: () => [makeInvestigation()],
      actions: [makeAction()],
    })
    renderWithProviders(<App />, { route: ROUTE })

    const note = await screen.findByRole('listitem', { name: 'Work note #21' })
    await userEvent.click(within(note).getByRole('button', { name: 'Reject' }))
    await userEvent.type(within(note).getByLabelText(/Why reject it/), 'Duplicate')
    const form = within(note).getByRole('form', { name: 'Reject Work note #21' })
    await userEvent.click(within(form).getByRole('button', { name: 'Reject' }))

    expect(await within(note).findByText('Rejected')).toBeInTheDocument()
    expect(sentBodies(fetchMock, 'POST')).toContainEqual({ note: 'Duplicate' })
  })

  it('shows a failed investigation and retries it', async () => {
    const fetchMock = mockInvestigationBackend({
      investigations: () => [
        makeInvestigation({
          status: 'failed',
          error: 'LLMRateLimited: rate limit reached',
          steps: steps(2, 2),
          report: null,
          root_causes: [],
        }),
      ],
      onRequest: (path) => (path === '/api/jobs/11/retry' ? jsonResponse({}, 202) : undefined),
    })
    renderWithProviders(<App />, { route: ROUTE })

    expect(await screen.findByText(/The investigation failed: LLMRateLimited/)).toBeInTheDocument()
    expect(screen.getByText('(failed)')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }))

    await waitFor(() => expect(requestedUrls(fetchMock)).toContain('/api/jobs/11/retry'))
  })

  it('lists earlier reports to compare', async () => {
    mockInvestigationBackend({
      investigations: () => [
        makeInvestigation({ id: 2, model: 'gemini-flash', root_causes: [] }),
        makeInvestigation({ id: 1 }),
      ],
    })
    renderWithProviders(<App />, { route: ROUTE })

    const history = await screen.findByLabelText('Report history')
    expect(await screen.findByRole('heading', { name: /Investigation #2/ })).toBeInTheDocument()
    await userEvent.selectOptions(history, '1')
    expect(await screen.findByRole('heading', { name: /Investigation #1/ })).toBeInTheDocument()
  })
})
