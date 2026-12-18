import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import App from '../App'
import { makeIncident } from '../test/fixtures'
import { jsonResponse, mockBackend, renderWithProviders, requestedUrls } from '../test/render'
import type { Incident, IncidentPage } from '../types/incident'

const TWO_INCIDENTS = [
  makeIncident(),
  makeIncident({
    id: 2,
    external_ref: 'INC-10011',
    title: 'Payment gateway timeouts during evening peak',
    priority: 'P2',
    status: 'Closed',
  }),
]

function page(items: Incident[], total = items.length, pageNumber = 1): IncidentPage {
  return { items, total, page: pageNumber, page_size: 20 }
}

/** A fake backend that returns `result` for every incident list request. */
function mockList(result: IncidentPage | ((url: URL) => IncidentPage)) {
  return mockBackend((url) => {
    if (url.pathname === '/api/incidents') {
      return jsonResponse(typeof result === 'function' ? result(url) : result)
    }
    return jsonResponse({ status: 'ok', version: '0.1.0', database: 'ok' })
  })
}

const location = () => screen.getByTestId('location').textContent

describe('IncidentListPage', () => {
  it('redirects / to the incident list and shows the incidents', async () => {
    const fetchMock = mockList(page(TWO_INCIDENTS))

    renderWithProviders(<App />, { route: '/' })

    expect(screen.getByRole('status')).toHaveTextContent('Loading incidents')
    expect(await screen.findByText('POS transactions failing intermittently')).toBeInTheDocument()
    expect(location()).toBe('/incidents')
    expect(requestedUrls(fetchMock)).toEqual(['/api/incidents?page_size=20'])

    const rows = screen.getAllByRole('row').slice(1) // skip the header row
    expect(rows).toHaveLength(2)
    expect(within(rows[1]).getByText('Closed')).toBeInTheDocument()
    expect(within(rows[1]).getByText('P2')).toBeInTheDocument()
    expect(screen.getByText('Showing 1–2 of 2')).toBeInTheDocument()
  })

  it('opens an incident when its code is clicked', async () => {
    mockBackend((url) => {
      if (url.pathname === '/api/incidents') return jsonResponse(page(TWO_INCIDENTS))
      if (url.pathname === '/api/incidents/2') return jsonResponse(TWO_INCIDENTS[1])
      return jsonResponse([]) // audit history
    })
    renderWithProviders(<App />, { route: '/incidents' })

    await userEvent.click(await screen.findByRole('link', { name: 'INC-10011' }))

    expect(location()).toBe('/incidents/2')
    expect(
      await screen.findByRole('heading', { name: 'Payment gateway timeouts during evening peak' }),
    ).toBeInTheDocument()
  })

  it('links to the new incident form', async () => {
    mockList(page(TWO_INCIDENTS))
    renderWithProviders(<App />, { route: '/incidents' })

    await userEvent.click(await screen.findByRole('link', { name: 'New incident' }))

    expect(location()).toBe('/incidents/new')
    expect(screen.getByRole('heading', { name: 'New incident' })).toBeInTheDocument()
  })

  it('searches after typing pauses and puts the search in the URL', async () => {
    const fetchMock = mockList(page(TWO_INCIDENTS))
    renderWithProviders(<App />, { route: '/incidents' })
    await screen.findByText('Showing 1–2 of 2')

    await userEvent.type(screen.getByRole('searchbox', { name: 'Search' }), 'pos')

    await waitFor(() => expect(location()).toBe('/incidents?q=pos'))
    await waitFor(() =>
      expect(requestedUrls(fetchMock)).toContain('/api/incidents?q=pos&page_size=20'),
    )
    // One request for the finished word, not one per key press.
    expect(requestedUrls(fetchMock).filter((url) => url.includes('q='))).toHaveLength(1)
  })

  it('filters by status and goes back to page 1', async () => {
    const fetchMock = mockList((url) =>
      page(TWO_INCIDENTS, 45, Number(url.searchParams.get('page') ?? 1)),
    )
    renderWithProviders(<App />, { route: '/incidents?page=2' })
    await screen.findByText('Showing 21–40 of 45')

    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Status' }), 'New')

    expect(location()).toBe('/incidents?status=New')
    await waitFor(() =>
      expect(requestedUrls(fetchMock)).toContain('/api/incidents?status=New&page_size=20'),
    )
  })

  it('reads filters, page and sort from the URL', async () => {
    const fetchMock = mockList(page(TWO_INCIDENTS, 45, 2))

    renderWithProviders(<App />, {
      route: '/incidents?priority=P1&environment=staging&sort=priority&page=2',
    })

    await screen.findByText('Showing 21–40 of 45')
    expect(screen.getByRole('combobox', { name: 'Priority' })).toHaveValue('P1')
    expect(screen.getByRole('combobox', { name: 'Environment' })).toHaveValue('staging')
    expect(screen.getByRole('combobox', { name: 'Sort' })).toHaveValue('priority')
    expect(requestedUrls(fetchMock)).toEqual([
      '/api/incidents?priority=P1&environment=staging&page=2&page_size=20&sort=priority',
    ])
  })

  it('ignores unknown values in the URL', async () => {
    const fetchMock = mockList(page(TWO_INCIDENTS))

    renderWithProviders(<App />, { route: '/incidents?status=Bogus&sort=hacked&page=-3' })

    await screen.findByText('Showing 1–2 of 2')
    expect(requestedUrls(fetchMock)).toEqual(['/api/incidents?page_size=20'])
  })

  it('moves between pages', async () => {
    const fetchMock = mockList((url) =>
      page(TWO_INCIDENTS, 45, Number(url.searchParams.get('page') ?? 1)),
    )
    renderWithProviders(<App />, { route: '/incidents' })
    await screen.findByText('Showing 1–20 of 45')
    expect(screen.getByRole('button', { name: 'Previous' })).toBeDisabled()

    await userEvent.click(screen.getByRole('button', { name: 'Next' }))

    expect(await screen.findByText('Showing 21–40 of 45')).toBeInTheDocument()
    expect(location()).toBe('/incidents?page=2')
    expect(requestedUrls(fetchMock)).toContain('/api/incidents?page=2&page_size=20')
  })

  it('shows an empty state with a way to clear the filters', async () => {
    mockList(page([]))
    renderWithProviders(<App />, { route: '/incidents?priority=P4&q=nothing' })

    expect(await screen.findByText('No incidents match these filters.')).toBeInTheDocument()
    const clearButtons = screen.getAllByRole('button', { name: 'Clear filters' })
    await userEvent.click(clearButtons[clearButtons.length - 1])

    expect(location()).toBe('/incidents')
    expect(screen.getByRole('searchbox', { name: 'Search' })).toHaveValue('')
  })

  it('explains how to load sample data when there are no incidents at all', async () => {
    mockList(page([]))
    renderWithProviders(<App />, { route: '/incidents' })

    expect(await screen.findByText(/No incidents yet/)).toHaveTextContent('app.scripts.seed')
  })

  it('shows the API error and retries', async () => {
    let fail = true
    mockBackend(() =>
      fail
        ? jsonResponse({ detail: 'Database is restarting' }, 503)
        : jsonResponse(page(TWO_INCIDENTS)),
    )
    renderWithProviders(<App />, { route: '/incidents' })

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Could not load incidents.')
    expect(alert).toHaveTextContent('Database is restarting')

    fail = false
    await userEvent.click(within(alert).getByRole('button', { name: 'Retry' }))

    expect(await screen.findByText('Showing 1–2 of 2')).toBeInTheDocument()
  })

  it('navigates to the system status page', async () => {
    mockList(page(TWO_INCIDENTS))
    renderWithProviders(<App />, { route: '/incidents' })

    await userEvent.click(screen.getByRole('link', { name: 'System status' }))

    expect(location()).toBe('/status')
    expect(screen.getByRole('heading', { name: 'System status' })).toBeInTheDocument()
  })
})
