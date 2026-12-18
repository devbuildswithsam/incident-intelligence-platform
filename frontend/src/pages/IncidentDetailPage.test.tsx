import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import App from '../App'
import { makeAuditEvent, makeIncident } from '../test/fixtures'
import { jsonResponse, mockBackend, renderWithProviders, sentBodies } from '../test/render'
import type { Incident } from '../types/incident'

const INCIDENT = makeIncident({ description: 'Card payments fail for about 30% of tills.' })

const HISTORY = [
  makeAuditEvent(),
  makeAuditEvent({
    id: 2,
    occurred_at: '2026-11-28T10:30:00Z',
    action: 'incident.status_changed',
    before: { status: 'New' },
    after: { status: 'In Progress' },
    note: 'Picked up by the payments team',
  }),
]

/** Fake backend for incident 1. PATCH applies the changes and returns the result. */
function mockIncident(incident: Incident = INCIDENT) {
  let current = incident
  return mockBackend((url, init) => {
    if (init.method === 'PATCH') {
      current = { ...current, ...(JSON.parse(String(init.body)) as Partial<Incident>) }
      return jsonResponse(current)
    }
    if (url.pathname === '/api/incidents/1') return jsonResponse(current)
    if (url.pathname === '/api/incidents/1/audit') return jsonResponse(HISTORY)
    return jsonResponse({ detail: 'Incident 99 not found' }, 404)
  })
}

describe('IncidentDetailPage', () => {
  it('shows the incident, its details and its history', async () => {
    mockIncident()
    renderWithProviders(<App />, { route: '/incidents/1' })

    expect(await screen.findByRole('heading', { name: INCIDENT.title })).toBeInTheDocument()
    expect(screen.getByText('INC-10025')).toBeInTheDocument()
    expect(screen.getByText(INCIDENT.description)).toBeInTheDocument()
    expect(screen.getByText('Retail POS application')).toBeInTheDocument()

    const history = await screen.findByRole('list', { name: 'Audit history' })
    const items = within(history).getAllByRole('listitem')
    expect(items).toHaveLength(2)
    expect(items[0]).toHaveTextContent('Created the incident')
    expect(items[0]).toHaveTextContent('Priority: P1')
    expect(items[1]).toHaveTextContent('Changed the status')
    expect(items[1]).toHaveTextContent('Picked up by the payments team')
    const row = within(items[1]).getByRole('row', { name: /Status/ })
    expect(row).toHaveTextContent('New')
    expect(row).toHaveTextContent('In Progress')
  })

  it('says when a Grafana alert opened the incident (OPS-80)', async () => {
    mockIncident(
      makeIncident({
        trigger_source: 'grafana',
        trigger_key: '0ee5eb34f8b9ac90',
        trigger_state: 'resolved',
        trigger_seen_at: '2026-11-28T10:40:00Z',
      }),
    )
    renderWithProviders(<App />, { route: '/incidents/1' })

    const note = await screen.findByText(/Opened by a Grafana alert/)
    expect(note).toHaveTextContent('the alert has resolved (the status is yours to change)')
    expect(note).toHaveTextContent('last notice')
  })

  it('shows no alert note for an incident a person opened', async () => {
    mockIncident()
    renderWithProviders(<App />, { route: '/incidents/1' })
    await screen.findByRole('heading', { name: INCIDENT.title })
    expect(screen.queryByText(/Opened by a/)).not.toBeInTheDocument()
  })

  it('changes the status with a PATCH that only contains the status', async () => {
    const fetchMock = mockIncident()
    renderWithProviders(<App />, { route: '/incidents/1' })
    const button = await screen.findByRole('button', { name: 'Change status' })
    expect(button).toBeDisabled() // nothing to change yet

    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Status' }), 'Resolved')
    await userEvent.click(button)

    expect(await screen.findByText('Resolved', { selector: '.badge' })).toBeInTheDocument()
    expect(sentBodies(fetchMock, 'PATCH')).toEqual([{ status: 'Resolved' }])
    expect(screen.getByRole('button', { name: 'Change status' })).toBeDisabled()
  })

  it('switches tabs with clicks and arrow keys', async () => {
    mockIncident()
    renderWithProviders(<App />, { route: '/incidents/1' })
    const overview = await screen.findByRole('tab', { name: 'Overview' })
    expect(overview).toHaveAttribute('aria-selected', 'true')

    await userEvent.click(screen.getByRole('tab', { name: 'Logs' }))
    expect(screen.getByRole('tabpanel')).toHaveTextContent('Upload a log file')
    expect(screen.getByTestId('location')).toHaveTextContent('/incidents/1?tab=logs')

    await userEvent.keyboard('{ArrowRight}')
    expect(screen.getByRole('tab', { name: 'Timeline' })).toHaveFocus()
    expect(screen.getByTestId('location')).toHaveTextContent('/incidents/1?tab=timeline')

    await userEvent.keyboard('{ArrowRight}')
    expect(screen.getByRole('tab', { name: 'Investigations' })).toHaveFocus()
    expect(screen.getByRole('tabpanel')).toHaveTextContent('Investigate')
  })

  it('opens the tab named in the URL', async () => {
    mockIncident()
    renderWithProviders(<App />, { route: '/incidents/1?tab=investigations' })

    const tab = await screen.findByRole('tab', { name: 'Investigations' })
    expect(tab).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('tabpanel')).toHaveTextContent('Investigate')
  })

  it('links to the edit form', async () => {
    mockIncident()
    renderWithProviders(<App />, { route: '/incidents/1' })

    await userEvent.click(await screen.findByRole('link', { name: 'Edit' }))

    expect(screen.getByTestId('location')).toHaveTextContent('/incidents/1/edit')
  })

  it('says "not found" for an unknown incident', async () => {
    mockIncident()
    renderWithProviders(<App />, { route: '/incidents/99' })

    expect(await screen.findByRole('heading', { name: 'Incident not found' })).toBeInTheDocument()
  })

  it('says "not found" for an address that is not a number, without a request', () => {
    const fetchMock = mockIncident()
    renderWithProviders(<App />, { route: '/incidents/abc' })

    expect(screen.getByRole('heading', { name: 'Incident not found' })).toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()
  })
})
