import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import App from '../../App'
import { installFakeXhr } from '../../test/fakeXhr'
import { makeErrorGroup, makeIncident, makeLogEntry, makeLogFile } from '../../test/fixtures'
import { jsonResponse, mockBackend, renderWithProviders, requestedUrls } from '../../test/render'
import type { LogFile, TimelineEvent } from '../../types/logs'

const PARSED = makeLogFile() // id 3, pos-gateway.log, 250 entries
const BROKEN = makeLogFile({
  id: 4,
  original_name: 'broken.json',
  status: 'failed',
  format: null,
  entry_count: null,
  parse_error: 'Not valid JSON on line 1',
})
const TOTAL = 250
const TIMELINE: TimelineEvent[] = [
  {
    time: '2026-11-28T10:02:00Z',
    kind: 'incident_started',
    title: 'Incident started',
    evidence_ids: [],
  },
  {
    time: '2026-11-28T10:02:00Z',
    kind: 'error_first_seen',
    title: 'First: Timeout calling card processor (spike)',
    evidence_ids: ['EV-GRP-1-3f2a9c01b4de', 'EV-LOG-3:47'],
  },
]

/**
 * A fake backend for incident 1. File 3 has entries on lines 1-250; with a
 * level filter only lines 47 and 120 match. Returns the fetch mock.
 */
function mockLogsBackend(files: LogFile[] = [PARSED, BROKEN]) {
  let currentFiles = files
  const fetchMock = mockBackend((url) => {
    const path = url.pathname
    if (path === '/api/incidents/1') return jsonResponse(makeIncident())
    if (path === '/api/incidents/1/audit') return jsonResponse([])
    if (path === '/api/incidents/1/logs') return jsonResponse(currentFiles)
    if (path === '/api/incidents/1/logs/facets') {
      return jsonResponse({
        services: ['payments', 'pos-gateway'],
        hosts: ['pos-app-01', 'pos-app-02'],
        first_timestamp: '2026-11-28T09:17:00Z',
        last_timestamp: '2026-11-28T10:45:00Z',
      })
    }
    if (path === '/api/incidents/1/logs/3/entries') return jsonResponse(entryPage(url))
    if (path === '/api/incidents/1/error-groups') return jsonResponse([makeErrorGroup()])
    if (path === '/api/incidents/1/timeline') return jsonResponse(TIMELINE)
    return jsonResponse({ detail: `${path} not found` }, 404)
  })
  return {
    fetchMock,
    setFiles: (next: LogFile[]) => {
      currentFiles = next
    },
  }
}

function entryPage(url: URL) {
  const limit = Number(url.searchParams.get('limit'))
  let offset = Number(url.searchParams.get('offset'))
  const lines = url.searchParams.getAll('level').length
    ? [47, 120]
    : Array.from({ length: TOTAL }, (_, i) => i + 1)
  const atLine = Number(url.searchParams.get('at_line'))
  const position = lines.indexOf(atLine)
  if (position >= 0) offset = position - (position % limit)
  return {
    items: lines.slice(offset, offset + limit).map((line_no) =>
      makeLogEntry({
        line_no,
        level: line_no === 47 || line_no === 120 ? 'ERROR' : 'INFO',
        ...(line_no === 47 && { message: 'Timeout calling card processor after 3000 ms' }),
      }),
    ),
    total: lines.length,
    offset,
    limit,
    target_line_no: position >= 0 ? atLine : null,
  }
}

const entryRequests = (fetchMock: ReturnType<typeof mockBackend>) =>
  requestedUrls(fetchMock).filter((u) => u.includes('/entries'))

const location = () => screen.getByTestId('location').textContent ?? ''

async function entriesTable() {
  return screen.findByRole('table', { name: 'Log entries' })
}

describe('Logs tab', () => {
  it('shows the files, the first parsed file’s entries, error groups and timeline', async () => {
    mockLogsBackend()
    renderWithProviders(<App />, { route: '/incidents/1?tab=logs' })

    const files = await screen.findByRole('table', { name: 'Log files' })
    expect(within(files).getByText('pos-gateway.log')).toBeInTheDocument()
    expect(within(files).getByText(/Could not be parsed: Not valid JSON/)).toBeInTheDocument()
    expect(within(files).getByRole('button', { name: 'View pos-gateway.log' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    expect(within(files).getByRole('link', { name: 'Download pos-gateway.log' })).toHaveAttribute(
      'href',
      '/api/incidents/1/logs/3/download',
    )

    const rows = within(await entriesTable()).getAllByRole('row')
    expect(rows).toHaveLength(101) // header + 100 entries
    expect(rows[1]).toHaveTextContent('Message on line 1')
    expect(screen.getByText(/Entries 1–100 of 250 · page 1 of 3/)).toBeInTheDocument()

    const groups = await screen.findByRole('list', { name: 'Error groups' })
    expect(groups).toHaveTextContent('Spike')
    expect(groups).toHaveTextContent('Timeout calling card processor after <NUM> ms')
    expect(groups).toHaveTextContent('×182')

    const timeline = await screen.findByRole('list', { name: 'Incident timeline' })
    expect(within(timeline).getAllByRole('listitem')).toHaveLength(2)
    // Only log lines get a button (named after the file), not the group ID.
    expect(within(timeline).getByRole('button', { name: 'pos-gateway.log:47' })).toBeVisible()
  })

  it('opens an evidence link on the right page with the line highlighted', async () => {
    const { fetchMock } = mockLogsBackend()
    renderWithProviders(<App />, { route: '/incidents/1?tab=logs&ev=EV-LOG-3:147' })

    const table = await entriesTable()
    const row = await within(table).findByRole('row', { current: true })
    expect(row).toHaveTextContent('Message on line 147')
    expect(row).toHaveClass('row--target')
    expect(screen.getByText(/page 2 of 3/)).toBeInTheDocument()
    expect(entryRequests(fetchMock).at(-1)).toContain('at_line=147')
  })

  it('jumps to an error group’s sample line', async () => {
    const { fetchMock } = mockLogsBackend()
    renderWithProviders(<App />, { route: '/incidents/1?tab=logs' })
    const groups = await screen.findByRole('list', { name: 'Error groups' })

    await userEvent.click(within(groups).getByRole('button', { name: 'Sample 1' }))

    const row = await within(await entriesTable()).findByRole('row', { current: true })
    expect(row).toHaveTextContent('Timeout calling card processor after 3000 ms')
    expect(location()).toContain('ev=EV-LOG-3%3A47')
    expect(entryRequests(fetchMock).at(-1)).toContain('at_line=47')
  })

  it('jumps to a timeline event’s line', async () => {
    mockLogsBackend()
    renderWithProviders(<App />, { route: '/incidents/1?tab=logs' })

    await userEvent.click(await screen.findByRole('button', { name: 'pos-gateway.log:47' }))

    const row = await within(await entriesTable()).findByRole('row', { current: true })
    expect(row).toHaveTextContent('Timeout calling card processor after 3000 ms')
  })

  it('filters by level and keeps the filter in the URL', async () => {
    const { fetchMock } = mockLogsBackend()
    renderWithProviders(<App />, { route: '/incidents/1?tab=logs' })
    await entriesTable()

    await userEvent.click(screen.getByRole('checkbox', { name: 'ERROR' }))

    await waitFor(() => expect(screen.getByText(/Entries 1–2 of 2/)).toBeInTheDocument())
    expect(entryRequests(fetchMock).at(-1)).toContain('level=ERROR')
    expect(location()).toContain('level=ERROR')
    expect(location()).toContain('file=3')
  })

  it('filters by service from the facets and by keyword after typing pauses', async () => {
    const { fetchMock } = mockLogsBackend()
    renderWithProviders(<App />, { route: '/incidents/1?tab=logs' })
    await entriesTable()
    const service = screen.getByRole('combobox', { name: 'Service' })
    await within(service).findByRole('option', { name: 'payments' })

    await userEvent.selectOptions(service, 'payments')
    await userEvent.type(screen.getByRole('searchbox', { name: 'Keyword' }), 'timeout')

    await waitFor(() => expect(entryRequests(fetchMock).at(-1)).toContain('q=timeout'))
    expect(entryRequests(fetchMock).at(-1)).toContain('service=payments')
    // One request for the whole word, not one per key press.
    expect(entryRequests(fetchMock).filter((u) => u.includes('q='))).toHaveLength(1)
  })

  it('sends the time range as UTC and clears all filters', async () => {
    const { fetchMock } = mockLogsBackend()
    renderWithProviders(<App />, {
      route: '/incidents/1?tab=logs&level=ERROR&q=timeout',
    })
    await entriesTable()
    expect(screen.getByRole('searchbox', { name: 'Keyword' })).toHaveValue('timeout')

    const from = screen.getByLabelText('From')
    await userEvent.type(from, '2026-11-28T10:30')
    await waitFor(() =>
      expect(entryRequests(fetchMock).at(-1)).toContain(
        `from=${encodeURIComponent(new Date(2026, 10, 28, 10, 30).toISOString())}`,
      ),
    )

    await userEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
    await waitFor(() => expect(entryRequests(fetchMock).at(-1)).not.toContain('level='))
    expect(location()).not.toMatch(/level=|q=|from=/)
    expect(screen.getByRole('searchbox', { name: 'Keyword' })).toHaveValue('')
  })

  it('pages through the entries', async () => {
    const { fetchMock } = mockLogsBackend()
    renderWithProviders(<App />, { route: '/incidents/1?tab=logs' })
    await entriesTable()

    await userEvent.click(screen.getByRole('button', { name: 'Next' }))

    await waitFor(() => expect(screen.getByText(/page 2 of 3/)).toBeInTheDocument())
    expect(entryRequests(fetchMock).at(-1)).toContain('offset=100')
    expect(location()).toContain('page=2')
    expect(screen.getByRole('button', { name: 'Previous' })).toBeEnabled()
  })

  it('says so when an evidence line does not exist', async () => {
    mockLogsBackend()
    renderWithProviders(<App />, { route: '/incidents/1?tab=logs&ev=EV-LOG-3:999' })

    expect(
      await screen.findByText('Line 999 of pos-gateway.log was not found.'),
    ).toBeInTheDocument()
  })

  it('says so when an evidence link names another incident’s file', async () => {
    mockLogsBackend()
    renderWithProviders(<App />, { route: '/incidents/1?tab=logs&ev=EV-LOG-77:1' })

    expect(await screen.findByText('Log file 77 is not part of this incident.')).toBeInTheDocument()
  })

  it('invites an upload when there are no files', async () => {
    mockLogsBackend([])
    renderWithProviders(<App />, { route: '/incidents/1?tab=logs' })

    expect(await screen.findByText(/No log files yet/)).toBeInTheDocument()
    expect(screen.queryByRole('table', { name: 'Log entries' })).not.toBeInTheDocument()
  })
})

describe('Log upload', () => {
  const file = (name: string, content = 'line one\n') =>
    new File([content], name, { type: 'text/plain' })

  it('uploads with a progress bar, then shows and selects the new file', async () => {
    const { fetchMock, setFiles } = mockLogsBackend([])
    const requests = installFakeXhr()
    renderWithProviders(<App />, { route: '/incidents/1?tab=logs' })
    await screen.findByText(/No log files yet/)

    await userEvent.upload(screen.getByLabelText('Upload a log file'), file('pos-gateway.log'))
    await userEvent.click(screen.getByRole('button', { name: 'Upload' }))

    expect(requests).toHaveLength(1)
    expect(requests[0].method).toBe('POST')
    expect(requests[0].url).toBe('/api/incidents/1/logs')
    expect(requests[0].file?.name).toBe('pos-gateway.log')

    requests[0].progress(50, 100)
    const bar = await screen.findByRole('progressbar', { name: 'Upload progress' })
    await waitFor(() => expect(bar).toHaveAttribute('value', '0.5'))

    setFiles([PARSED])
    requests[0].respond(201, PARSED)

    expect(
      await screen.findByText('Uploaded pos-gateway.log: text format, 250 entries.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
    await waitFor(() => expect(location()).toContain('file=3'))
    // The file list (and the rest of the tab) was loaded again.
    await screen.findByRole('table', { name: 'Log files' })
    expect(requestedUrls(fetchMock).filter((u) => u === '/api/incidents/1/logs')).toHaveLength(2)
  })

  it('waits for the background parsing, then shows the parsed file', async () => {
    const waiting = makeLogFile({ status: 'uploaded', format: null, entry_count: null })
    const { fetchMock, setFiles } = mockLogsBackend([])
    const requests = installFakeXhr()
    renderWithProviders(<App />, { route: '/incidents/1?tab=logs' })
    await screen.findByText(/No log files yet/)

    await userEvent.upload(screen.getByLabelText('Upload a log file'), file('pos-gateway.log'))
    await userEvent.click(screen.getByRole('button', { name: 'Upload' }))
    setFiles([waiting])
    requests[0].respond(201, waiting)

    expect(
      await screen.findByText('Uploaded pos-gateway.log. Parsing it in the background…'),
    ).toBeInTheDocument()
    expect(await screen.findByText('Parsing…')).toBeInTheDocument()
    // The new file is selected (the URL updates a moment later).
    expect(await screen.findByText(/Its entries appear here when it’s done/)).toBeInTheDocument()
    const groupLoads = () =>
      requestedUrls(fetchMock).filter((u) => u.startsWith('/api/incidents/1/error-groups')).length
    const loadsWhileWaiting = groupLoads()

    // The worker finishes: the next poll of the file list sees it parsed.
    setFiles([PARSED])

    expect(
      await screen.findByText(
        'Uploaded pos-gateway.log: text format, 250 entries.',
        {},
        { timeout: 3000 },
      ),
    ).toBeInTheDocument()
    expect(screen.queryByText('Parsing…')).not.toBeInTheDocument()
    // The error groups (built from the entries) were loaded again.
    await waitFor(() => expect(groupLoads()).toBeGreaterThan(loadsWhileWaiting))
  })

  it('refuses a file type the backend would refuse, without uploading', async () => {
    mockLogsBackend([])
    const requests = installFakeXhr()
    renderWithProviders(<App />, { route: '/incidents/1?tab=logs' })
    await screen.findByText(/No log files yet/)

    // applyAccept: false lets the test pick a file the picker would hide.
    const user = userEvent.setup({ applyAccept: false })
    await user.upload(screen.getByLabelText('Upload a log file'), file('report.pdf'))

    expect(screen.getByRole('alert')).toHaveTextContent('"report.pdf" is not a log file')
    expect(screen.getByRole('button', { name: 'Upload' })).toBeDisabled()
    expect(requests).toHaveLength(0)
  })

  it('shows the backend’s message when it refuses the file', async () => {
    mockLogsBackend([])
    const requests = installFakeXhr()
    renderWithProviders(<App />, { route: '/incidents/1?tab=logs' })
    await screen.findByText(/No log files yet/)

    await userEvent.upload(screen.getByLabelText('Upload a log file'), file('huge.log'))
    await userEvent.click(screen.getByRole('button', { name: 'Upload' }))
    requests[0].respond(413, { detail: 'The file is larger than the 20 MB limit.' })

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Upload failed: The file is larger than the 20 MB limit.',
    )
  })

  it('reports a file that was stored but could not be parsed', async () => {
    mockLogsBackend([])
    const requests = installFakeXhr()
    renderWithProviders(<App />, { route: '/incidents/1?tab=logs' })
    await screen.findByText(/No log files yet/)

    await userEvent.upload(screen.getByLabelText('Upload a log file'), file('broken.json'))
    await userEvent.click(screen.getByRole('button', { name: 'Upload' }))
    requests[0].respond(201, BROKEN)

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Uploaded broken.json, but it could not be parsed: Not valid JSON on line 1',
    )
  })
})
