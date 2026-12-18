import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import App from '../App'
import { makeIncident } from '../test/fixtures'
import { jsonResponse, mockBackend, renderWithProviders, sentBodies } from '../test/render'
import type { Incident } from '../types/incident'

function mockIncident() {
  let current = makeIncident()
  return mockBackend((url, init) => {
    if (init.method === 'PATCH') {
      current = { ...current, ...(JSON.parse(String(init.body)) as Partial<Incident>) }
      return jsonResponse(current)
    }
    if (url.pathname === '/api/incidents/1') return jsonResponse(current)
    return jsonResponse([]) // audit history
  })
}

const location = () => screen.getByTestId('location').textContent

describe('EditIncidentPage', () => {
  it('fills the form with the current values', async () => {
    mockIncident()
    renderWithProviders(<App />, { route: '/incidents/1/edit' })

    expect(await screen.findByLabelText('Title')).toHaveValue(makeIncident().title)
    expect(screen.getByLabelText('Priority')).toHaveValue('P1')
    expect(screen.getByLabelText('Affected system')).toHaveValue('Retail POS application')
    expect(screen.getByLabelText('Resolved (your local time)')).toHaveValue('')
  })

  it('sends only the fields that changed', async () => {
    const fetchMock = mockIncident()
    renderWithProviders(<App />, { route: '/incidents/1/edit' })
    const title = await screen.findByLabelText('Title')

    await userEvent.clear(title)
    await userEvent.type(title, 'POS card payments failing')
    await userEvent.selectOptions(screen.getByLabelText('Priority'), 'P2')
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }))

    expect(
      await screen.findByRole('heading', { name: 'POS card payments failing' }),
    ).toBeInTheDocument()
    expect(location()).toBe('/incidents/1')
    expect(sentBodies(fetchMock, 'PATCH')).toEqual([
      { title: 'POS card payments failing', priority: 'P2' },
    ])
  })

  it('sends nothing when nothing changed', async () => {
    const fetchMock = mockIncident()
    renderWithProviders(<App />, { route: '/incidents/1/edit' })

    await userEvent.click(await screen.findByRole('button', { name: 'Save changes' }))

    expect(await screen.findByRole('heading', { name: makeIncident().title })).toBeInTheDocument()
    expect(location()).toBe('/incidents/1')
    expect(sentBodies(fetchMock, 'PATCH')).toEqual([])
  })

  it('goes back to the incident on Cancel', async () => {
    mockIncident()
    renderWithProviders(<App />, { route: '/incidents/1/edit' })

    await userEvent.click(await screen.findByRole('button', { name: 'Cancel' }))

    expect(location()).toBe('/incidents/1')
  })
})
