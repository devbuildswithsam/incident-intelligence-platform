import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../App'
import { installFakeXhr } from '../test/fakeXhr'
import {
  jsonResponse,
  mockBackend,
  renderWithProviders,
  requestedUrls,
  sentBodies,
} from '../test/render'
import type {
  AskResponse,
  DocumentDetail,
  DocumentListItem,
  IndexStatus,
  SearchHit,
  SearchResponse,
} from '../types/knowledge'

// Fictional knowledge base data.
const MODEL = { provider: 'mock', model: 'mock-hash', model_version: '1', dimension: 384 }
const CONFIG = {
  ...MODEL,
  id: 1,
  fingerprint: 'abc',
  chunking_version: 'md-headings-v1:1200:200',
  status: 'active' as const,
  created_at: '2026-12-01T10:00:00Z',
  activated_at: '2026-12-01T10:00:00Z',
}

function makeDocument(overrides: Partial<DocumentListItem> = {}): DocumentListItem {
  return {
    id: 7,
    title: 'Payment gateway DB pool SOP',
    original_name: 'sop-payment-gateway.md',
    file_type: 'md',
    category: 'sop',
    content_type: 'text/markdown',
    size_bytes: 2048,
    sha256: 'f'.repeat(64),
    status: 'ready',
    page_count: 1,
    char_count: 1800,
    redaction_counts: { email: 1 },
    error: null,
    job_id: 11,
    uploaded_at: '2026-12-01T10:00:00Z',
    processed_at: '2026-12-01T10:00:02Z',
    chunk_count: 4,
    embedded_chunk_count: 4,
    embedding_model: MODEL,
    ...overrides,
  }
}

function makeDetail(status: DocumentDetail['status'], overrides: Partial<DocumentDetail> = {}) {
  const done = status === 'ready'
  const names = ['extract', 'redact', 'chunk', 'embed', 'finish']
  return {
    ...makeDocument({ status, ...overrides }),
    chunk_count: done ? 4 : 0,
    embedded_chunk_count: done ? 4 : 0,
    job: {
      id: 11,
      type: 'ingest_document',
      status: done ? 'succeeded' : 'running',
      incident_id: null,
      error: null,
      attempts: 1,
      created_at: '2026-12-01T10:00:00Z',
      started_at: '2026-12-01T10:00:00Z',
      finished_at: done ? '2026-12-01T10:00:02Z' : null,
      heartbeat_at: null,
      steps: names.map((name, position) => ({
        position,
        name,
        status: done || position < 2 ? 'succeeded' : position === 2 ? 'running' : 'pending',
        started_at: null,
        finished_at: null,
        message: name === 'finish' && done ? 'Ready: 1 page, 4 chunks' : null,
      })),
    },
  } as DocumentDetail
}

function makeHit(overrides: Partial<SearchHit> = {}): SearchHit {
  return {
    evidence_id: 'EV-DOC-7#c2',
    chunk_id: 30,
    document_id: 7,
    document_title: 'Payment gateway DB pool SOP',
    document_category: 'sop',
    chunk_index: 2,
    section: 'Payment gateway DB pool SOP > Recovery',
    page: null,
    text: 'Raise the pool size to 80 and restart the gateway pods one by one.',
    score: 0.82,
    keyword_coverage: 0.75,
    relevant: true,
    ...overrides,
  }
}

function searchResponse(results: SearchHit[], overrides: Partial<SearchResponse> = {}) {
  return {
    query: 'pool exhausted',
    redactions: {},
    status: 'ok',
    message: null,
    embedding_config: CONFIG,
    top_k: 5,
    min_score: 0.3,
    min_keyword_coverage: 0.2,
    results,
    ...overrides,
  } as SearchResponse
}

function askResponse(overrides: Partial<AskResponse> = {}): AskResponse {
  return {
    question: 'How do I recover?',
    status: 'answered',
    answer: 'Raise the pool size to 80 [EV-DOC-7#c2]. <b>Never</b> skip the restart.',
    message: null,
    citations: [makeHit()],
    invalid_citations: [],
    citation_score: 1,
    sources: [makeHit()],
    search: searchResponse([makeHit()]),
    provider: 'mock',
    model: 'mock-llm',
    prompt_version: 'kb_answer_v1',
    repaired: false,
    guardrails: [],
    ...overrides,
  }
}

function indexStatus(overrides: Partial<IndexStatus> = {}): IndexStatus {
  const active = { ...CONFIG, retired_at: null, chunks: 4, embedded_chunks: 4 }
  return {
    settings_fingerprint: 'abc',
    rebuild_needed: false,
    message: 'The index uses the configured embedding settings.',
    active,
    target: null,
    configs: [active],
    job: null,
    ...overrides,
  }
}

/** A fake backend for the Knowledge page. Returns the fetch mock and setters. */
function mockKnowledgeBackend(
  options: {
    documents?: DocumentListItem[]
    detail?: () => DocumentDetail
    ask?: AskResponse
    search?: SearchResponse
    index?: IndexStatus
  } = {},
) {
  return mockBackend((url, init) => {
    const path = url.pathname
    if (path === '/api/documents') return jsonResponse(options.documents ?? [makeDocument()])
    if (path === '/api/documents/7') return jsonResponse(options.detail?.() ?? makeDetail('ready'))
    if (path === '/api/documents/7/chunks') {
      return jsonResponse({ document_id: 7, embedding_config: CONFIG, chunks: [] })
    }
    if (path === '/api/knowledge/ask') return jsonResponse(options.ask ?? askResponse())
    if (path === '/api/knowledge/search') {
      return jsonResponse(options.search ?? searchResponse([makeHit()]))
    }
    if (path === '/api/knowledge/reembed' && init.method === 'POST') {
      return jsonResponse({ id: 99, status: 'queued', steps: [] }, 202)
    }
    if (path === '/api/knowledge/reembed') return jsonResponse(options.index ?? indexStatus())
    return jsonResponse({ detail: `${path} not found` }, 404)
  })
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('KnowledgePage', () => {
  it('is in the navigation and lists documents with status, chunks and embedding model', async () => {
    mockKnowledgeBackend({
      documents: [
        makeDocument(),
        makeDocument({
          id: 8,
          title: 'POS offline guide',
          status: 'processing',
          category: 'guide',
          chunk_count: 0,
          embedded_chunk_count: 0,
          embedding_model: null,
        }),
      ],
    })
    renderWithProviders(<App />, { route: '/incidents' })

    await userEvent.click(screen.getByRole('link', { name: 'Knowledge' }))
    expect(screen.getByRole('heading', { name: 'Knowledge base' })).toBeInTheDocument()

    const table = await screen.findByRole('table', { name: 'Knowledge base documents' })
    const rows = within(table).getAllByRole('row')
    expect(rows[1]).toHaveTextContent('Payment gateway DB pool SOP')
    expect(rows[1]).toHaveTextContent('SOP / runbook')
    expect(rows[1]).toHaveTextContent('Ready')
    expect(rows[1]).toHaveTextContent('mock/mock-hash (384 dims)')
    expect(rows[2]).toHaveTextContent('Processing…')
    expect(rows[2]).toHaveTextContent('Troubleshooting guide')
  })

  it('uploads a document with its category and follows the ingestion until ready', async () => {
    const requests = installFakeXhr()
    let polls = 0
    const fetchMock = mockKnowledgeBackend({
      detail: () => (++polls >= 2 ? makeDetail('ready') : makeDetail('processing')),
    })
    renderWithProviders(<App />, { route: '/knowledge' })

    const form = screen.getByRole('form', { name: 'Upload a document' })
    const file = new File(['# Pool SOP\n\nRaise the pool.'], 'pool-sop.md', {
      type: 'text/markdown',
    })
    await userEvent.upload(within(form).getByLabelText('File'), file)
    await userEvent.type(within(form).getByLabelText('Title (optional)'), 'Pool SOP')
    await userEvent.selectOptions(within(form).getByLabelText('Category'), 'rca')
    await userEvent.click(within(form).getByRole('button', { name: 'Upload' }))

    await waitFor(() => expect(requests).toHaveLength(1))
    const [request] = requests
    expect(request.url).toBe('/api/documents')
    expect(request.file?.name).toBe('pool-sop.md')
    expect(request.body?.get('title')).toBe('Pool SOP')
    expect(request.body?.get('category')).toBe('rca')
    request.progress(50, 100)
    expect(await screen.findByRole('progressbar', { name: 'Upload progress' })).toHaveValue(0.5)
    request.respond(201, makeDetail('processing'))

    // The document opens with its steps; polling moves it to Ready.
    const panel = await screen.findByRole('region', { name: 'Document details' })
    expect(within(panel).getByRole('list', { name: 'Ingestion steps' })).toHaveTextContent(
      'Cut it into passages',
    )
    expect(within(panel).getByText(/Ingesting in the background/)).toBeInTheDocument()
    expect(
      await within(panel).findByText('Ready: 1 page, 4 chunks', {}, { timeout: 4000 }),
    ).toBeInTheDocument()
    expect(
      await within(panel).findByText(/mock\/mock-hash \(version 1, 384 dimensions\)/),
    ).toBeInTheDocument()
    expect(requestedUrls(fetchMock).filter((u) => u === '/api/documents/7').length).toBeGreaterThan(
      0,
    )
  }, 10_000)

  it('refuses an unsupported file before uploading, and shows a duplicate refused by the server', async () => {
    const requests = installFakeXhr()
    mockKnowledgeBackend()
    renderWithProviders(<App />, { route: '/knowledge' })
    const form = screen.getByRole('form', { name: 'Upload a document' })
    const input = within(form).getByLabelText('File')

    await userEvent.upload(input, new File(['x'], 'notes.docx'), { applyAccept: false })
    await userEvent.click(within(form).getByRole('button', { name: 'Upload' }))
    expect(await within(form).findByRole('alert')).toHaveTextContent('not a supported document')
    expect(requests).toHaveLength(0)

    await userEvent.upload(input, new File(['# SOP'], 'pool.md'))
    await userEvent.click(within(form).getByRole('button', { name: 'Upload' }))
    await waitFor(() => expect(requests).toHaveLength(1))
    requests[0].respond(409, {
      detail:
        "This file is already in the knowledge base as 'Pool SOP' (document 7, status ready).",
    })
    expect(await within(form).findByRole('alert')).toHaveTextContent(
      'already in the knowledge base',
    )
  })

  it('answers with citations as buttons that open the cited passage, as plain text', async () => {
    const fetchMock = mockKnowledgeBackend()
    renderWithProviders(<App />, { route: '/knowledge' })

    await userEvent.type(screen.getByLabelText('Your question'), 'How do I recover the pool?')
    await userEvent.click(screen.getByRole('button', { name: 'Ask' }))
    expect(sentBodies(fetchMock, 'POST')).toEqual([{ question: 'How do I recover the pool?' }])

    const answer = await screen.findByText(/Raise the pool size to 80/)
    // The model's text is never HTML: the tag is shown as typed.
    expect(answer.closest('p')).toHaveTextContent('<b>Never</b> skip the restart.')
    expect(document.querySelector('.answer b')).toBeNull()

    await userEvent.click(
      screen.getByRole('button', { name: 'Open source 1: Payment gateway DB pool SOP' }),
    )
    const passage = screen.getByRole('dialog', { name: 'Passage EV-DOC-7#c2' })
    expect(passage).toHaveTextContent('Payment gateway DB pool SOP · Recovery')
    expect(passage).toHaveTextContent('restart the gateway pods one by one')
    await userEvent.click(within(passage).getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('says plainly when there is not enough evidence to answer', async () => {
    mockKnowledgeBackend({
      ask: askResponse({
        status: 'insufficient_evidence',
        answer: '',
        message: 'No passage scored above the relevance threshold.',
        citations: [],
        sources: [],
        provider: null,
        model: null,
      }),
    })
    renderWithProviders(<App />, { route: '/knowledge' })

    await userEvent.type(screen.getByLabelText('Your question'), 'Who won the cup?')
    await userEvent.click(screen.getByRole('button', { name: 'Ask' }))
    expect(
      await screen.findByText('Not enough evidence in the knowledge base to answer this.'),
    ).toBeInTheDocument()
    expect(screen.getByText('No passage scored above the relevance threshold.')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Sources' })).not.toBeInTheDocument()
  })

  it('warns when the answer cites none of its passages', async () => {
    mockKnowledgeBackend({
      ask: askResponse({
        status: 'unsupported',
        answer: 'Restart everything [EV-DOC-9#c0].',
        message: 'The answer cites no passage it was shown.',
        citations: [],
        invalid_citations: [{ evidence_id: 'EV-DOC-9#c0', reason: 'not shown to the model' }],
      }),
    })
    renderWithProviders(<App />, { route: '/knowledge' })

    await userEvent.type(screen.getByLabelText('Your question'), 'How?')
    await userEvent.click(screen.getByRole('button', { name: 'Ask' }))
    expect(await screen.findByText(/Unsupported: The answer cites no passage/)).toBeInTheDocument()
    expect(screen.getByText('EV-DOC-9#c0').tagName).toBe('S')
  })

  it('searches and lists ranked passages; weak matches are marked', async () => {
    const fetchMock = mockKnowledgeBackend({
      search: searchResponse([
        makeHit(),
        makeHit({
          evidence_id: 'EV-DOC-8#c0',
          document_title: 'POS offline guide',
          section: null,
          page: 3,
          score: 0.31,
          relevant: false,
        }),
      ]),
    })
    renderWithProviders(<App />, { route: '/knowledge' })

    await userEvent.type(screen.getByLabelText('Find passages'), 'pool exhausted')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    expect(sentBodies(fetchMock, 'POST')).toEqual([{ query: 'pool exhausted' }])

    const results = await screen.findByRole('list', { name: 'Search results' })
    const items = within(results).getAllByRole('listitem')
    expect(items[0]).toHaveTextContent('EV-DOC-7#c2 · score 0.82')
    expect(items[0]).not.toHaveTextContent('weak match')
    expect(items[1]).toHaveTextContent('POS offline guide · page 3')
    expect(items[1]).toHaveTextContent('weak match')

    await userEvent.click(
      within(items[1]).getByRole('button', { name: 'POS offline guide · page 3' }),
    )
    expect(screen.getByRole('dialog', { name: 'Passage EV-DOC-8#c0' })).toBeInTheDocument()
  })

  it('does not send an empty search', async () => {
    const fetchMock = mockKnowledgeBackend()
    renderWithProviders(<App />, { route: '/knowledge' })
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByText('Type something first')).toBeInTheDocument()
    expect(sentBodies(fetchMock, 'POST')).toEqual([])
  })

  it('shows the index status and rebuilds only after a confirmation', async () => {
    const confirm = vi.spyOn(window, 'confirm')
    const fetchMock = mockKnowledgeBackend({
      index: indexStatus({
        rebuild_needed: true,
        message: 'The settings point to another embedding configuration.',
      }),
    })
    renderWithProviders(<App />, { route: '/knowledge' })

    const panel = await screen.findByRole('region', { name: 'Search index' })
    expect(await within(panel).findByText(/another embedding configuration/)).toBeInTheDocument()
    expect(panel).toHaveTextContent('Searches use mock/mock-hash (384 dimensions')

    confirm.mockReturnValueOnce(false)
    await userEvent.click(within(panel).getByRole('button', { name: 'Rebuild index' }))
    expect(sentBodies(fetchMock, 'POST')).toEqual([])

    confirm.mockReturnValueOnce(true)
    await userEvent.click(within(panel).getByRole('button', { name: 'Rebuild index' }))
    await waitFor(() => expect(sentBodies(fetchMock, 'POST')).toEqual([{}]))
  })

  it('disables the rebuild when the index already uses the settings', async () => {
    mockKnowledgeBackend()
    renderWithProviders(<App />, { route: '/knowledge' })
    const panel = await screen.findByRole('region', { name: 'Search index' })
    expect(await within(panel).findByRole('button', { name: 'Rebuild index' })).toBeDisabled()
  })
})
