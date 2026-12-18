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
import type { MarkerCreate, TimelineEvent, TimelineMarker } from '../../types/logs'

const STARTED: TimelineEvent = {
  time: '2026-11-28T10:02:00Z',
  kind: 'incident_started',
  title: 'Incident started',
  evidence_ids: [],
}
const ERRORS: TimelineEvent = {
  time: '2026-11-28T10:03:00Z',
  kind: 'error_first_seen',
  title: 'First: Timeout calling card processor',
  evidence_ids: ['EV-GRP-1-3f2a9c01b4de', 'EV-LOG-3:47'],
}
const DEPLOYED: TimelineEvent = {
  time: '2026-11-28T09:55:00Z',
  kind: 'marker',
  title: 'Deployment: Deployed pos-gateway v3.1 (added by local-engineer)',
  evidence_ids: ['EV-MRK-5'],
}

/**
 * A fake backend for incident 1 whose timeline follows the markers: POST adds
 * one (id 6), DELETE removes it. 422 if the title is "bad title".
 */
function mockTimelineBackend(initial: TimelineEvent[] = [DEPLOYED, STARTED, ERRORS]) {
  let events = initial
  return mockBackend((url, init) => {
    const path = url.pathname
    if (path === '/api/incidents/1') return jsonResponse(makeIncident())
    if (path === '/api/incidents/1/logs') return jsonResponse([makeLogFile()])
    if (path === '/api/incidents/1/timeline') return jsonResponse(events)
    if (path === '/api/incidents/1/audit') return jsonResponse([])
    if (path === '/api/incidents/1/markers' && init.method === 'POST') {
      const body = JSON.parse(String(init.body)) as MarkerCreate
      if (body.title === 'bad title') {
        return jsonResponse(
          { detail: [{ loc: ['body', 'title'], msg: 'Title is not allowed' }] },
          422,
        )
      }
      const marker: TimelineMarker = {
        ...body,
        details: body.details ?? null,
        id: 6,
        incident_id: 1,
        evidence_id: 'EV-MRK-6',
        created_by: 'local-engineer',
        created_at: '2026-11-28T11:00:00Z',
      }
      events = [
        ...events,
        {
          time: body.time,
          kind: 'marker',
          title: `Change: ${body.title}`,
          evidence_ids: ['EV-MRK-6'],
        },
      ]
      return jsonResponse(marker, 201)
    }
    if (path === '/api/incidents/1/markers/5' && init.method === 'DELETE') {
      events = events.filter((event) => !event.evidence_ids.includes('EV-MRK-5'))
      return new Response(null, { status: 204 })
    }
    return jsonResponse({ detail: `${path} not found` }, 404)
  })
}

const timelineList = () => screen.findByRole('list', { name: 'Incident timeline' })
const location = () => screen.getByTestId('location').textContent ?? ''

describe('Timeline tab', () => {
  it('shows every event, with markers and their evidence ID', async () => {
    mockTimelineBackend()
    renderWithProviders(<App />, { route: '/incidents/1?tab=timeline' })

    const items = within(await timelineList()).getAllByRole('listitem')
    expect(items).toHaveLength(3)
    expect(items[0]).toHaveTextContent('Marker (added by an engineer)')
    expect(items[0]).toHaveTextContent('Deployment: Deployed pos-gateway v3.1')
    expect(within(items[0]).getByText('EV-MRK-5')).toBeInTheDocument()
    expect(items[2]).toHaveTextContent('Errors start')
  })

  it('opens a log line in the Logs tab', async () => {
    mockTimelineBackend()
    renderWithProviders(<App />, { route: '/incidents/1?tab=timeline' })

    await userEvent.click(await screen.findByRole('button', { name: 'pos-gateway.log:47' }))

    expect(location()).toBe('/incidents/1?tab=logs&ev=EV-LOG-3%3A47')
    expect(screen.getByRole('tab', { name: 'Logs' })).toHaveAttribute('aria-selected', 'true')
  })

  it('adds a marker and shows it in the timeline', async () => {
    const fetchMock = mockTimelineBackend()
    renderWithProviders(<App />, { route: '/incidents/1?tab=timeline' })
    await timelineList()

    await userEvent.click(screen.getByRole('button', { name: 'Add marker' }))
    const form = screen.getByRole('form', { name: 'Add a marker' })
    await userEvent.type(within(form).getByLabelText('When (your local time)'), '2026-11-28T09:40')
    await userEvent.selectOptions(within(form).getByLabelText('Kind'), 'Config change')
    await userEvent.type(within(form).getByLabelText('What changed'), '  DB pool 50 -> 10 ')
    await userEvent.click(within(form).getByRole('button', { name: 'Add marker' }))

    expect(await screen.findByRole('status')).toHaveTextContent(
      'Added “DB pool 50 -> 10” as EV-MRK-6.',
    )
    expect(sentBodies(fetchMock, 'POST')).toEqual([
      {
        time: new Date(2026, 10, 28, 9, 40).toISOString(),
        kind: 'config_change',
        title: 'DB pool 50 -> 10',
        details: null,
      },
    ])
    // The timeline was loaded again and shows the new marker.
    await waitFor(() =>
      expect(
        within(screen.getByRole('list', { name: 'Incident timeline' })).getAllByRole('listitem'),
      ).toHaveLength(4),
    )
    expect(screen.getByText('EV-MRK-6', { selector: 'li code' })).toBeInTheDocument()
    expect(screen.queryByRole('form', { name: 'Add a marker' })).not.toBeInTheDocument()
  })

  it('refreshes the incident History after adding a marker', async () => {
    const fetchMock = mockTimelineBackend()
    // As in the app, data younger than 30 s counts as fresh and is not reloaded.
    renderWithProviders(<App />, { route: '/incidents/1', staleTime: 30_000 })
    const historyLoads = () => requestedUrls(fetchMock).filter((url) => url.endsWith('/audit'))
    await waitFor(() => expect(historyLoads()).toHaveLength(1))

    await userEvent.click(screen.getByRole('tab', { name: 'Timeline' }))
    await timelineList()
    await userEvent.click(screen.getByRole('button', { name: 'Add marker' }))
    const form = screen.getByRole('form', { name: 'Add a marker' })
    await userEvent.type(within(form).getByLabelText('When (your local time)'), '2026-11-28T09:40')
    await userEvent.type(within(form).getByLabelText('What changed'), 'Deployed v3.2')
    await userEvent.click(within(form).getByRole('button', { name: 'Add marker' }))
    await screen.findByRole('status')

    // Without the refresh, the History (loaded seconds ago) would not be asked for again.
    await userEvent.click(screen.getByRole('tab', { name: 'Overview' }))
    await waitFor(() => expect(historyLoads()).toHaveLength(2))
  })

  it('checks the form before sending anything', async () => {
    const fetchMock = mockTimelineBackend()
    renderWithProviders(<App />, { route: '/incidents/1?tab=timeline' })
    await timelineList()

    await userEvent.click(screen.getByRole('button', { name: 'Add marker' }))
    const form = screen.getByRole('form', { name: 'Add a marker' })
    await userEvent.type(within(form).getByLabelText('What changed'), 'ab')
    await userEvent.click(within(form).getByRole('button', { name: 'Add marker' }))

    expect(await within(form).findByText('When did it happen?')).toBeInTheDocument()
    expect(within(form).getByText('Title must be at least 3 characters')).toBeInTheDocument()
    expect(within(form).getByLabelText('What changed')).toHaveAttribute('aria-invalid', 'true')
    expect(sentBodies(fetchMock, 'POST')).toEqual([])
  })

  it('shows the backend’s message next to the field', async () => {
    mockTimelineBackend()
    renderWithProviders(<App />, { route: '/incidents/1?tab=timeline' })
    await timelineList()

    await userEvent.click(screen.getByRole('button', { name: 'Add marker' }))
    const form = screen.getByRole('form', { name: 'Add a marker' })
    await userEvent.type(within(form).getByLabelText('When (your local time)'), '2026-11-28T09:40')
    await userEvent.type(within(form).getByLabelText('What changed'), 'bad title')
    await userEvent.click(within(form).getByRole('button', { name: 'Add marker' }))

    expect(await within(form).findByText('Title is not allowed')).toBeInTheDocument()
  })

  it('deletes a marker after confirmation', async () => {
    const fetchMock = mockTimelineBackend()
    renderWithProviders(<App />, { route: '/incidents/1?tab=timeline' })
    await timelineList()

    await userEvent.click(screen.getByRole('button', { name: 'Delete marker EV-MRK-5' }))
    await userEvent.click(screen.getByRole('button', { name: 'Keep' }))
    expect(requestedUrls(fetchMock).some((u) => u.includes('/markers/5'))).toBe(false)

    await userEvent.click(screen.getByRole('button', { name: 'Delete marker EV-MRK-5' }))
    await userEvent.click(screen.getByRole('button', { name: 'Confirm delete' }))

    await waitFor(() => expect(screen.queryByText('EV-MRK-5')).not.toBeInTheDocument())
    const call = fetchMock.mock.calls.find(([input]) => String(input).includes('/markers/5'))
    expect(call?.[1]?.method).toBe('DELETE')
  })

  it('shows markers in the Logs tab timeline too, without a delete button', async () => {
    mockTimelineBackend()
    renderWithProviders(<App />, { route: '/incidents/1?tab=logs' })

    const list = await timelineList()
    expect(within(list).getByText('EV-MRK-5')).toBeInTheDocument()
    expect(within(list).queryByRole('button', { name: /Delete marker/ })).not.toBeInTheDocument()
  })
})
