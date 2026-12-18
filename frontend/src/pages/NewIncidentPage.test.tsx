import { fireEvent, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import App from '../App'
import { makeIncident } from '../test/fixtures'
import { jsonResponse, mockBackend, renderWithProviders, sentBodies } from '../test/render'

const location = () => screen.getByTestId('location').textContent

/** Fake backend: POST creates incident 7; GETs return it and an empty history. */
function mockCreate(postResponse = () => jsonResponse(makeIncident({ id: 7 }), 201)) {
  return mockBackend((url, init) => {
    if (init.method === 'POST') return postResponse()
    if (url.pathname === '/api/incidents/7') return jsonResponse(makeIncident({ id: 7 }))
    return jsonResponse([])
  })
}

// datetime-local inputs are set with fireEvent.change (jsdom can't type into them).
function setTime(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } })
}

async function fillRequiredFields() {
  await userEvent.type(screen.getByLabelText('Title'), '  Card payments declined  ')
  await userEvent.selectOptions(screen.getByLabelText('Priority'), 'P2')
  await userEvent.type(screen.getByLabelText('Affected system'), 'Payment gateway')
}

describe('NewIncidentPage', () => {
  it('shows the rules that are broken and sends nothing', async () => {
    const fetchMock = mockCreate()
    renderWithProviders(<App />, { route: '/incidents/new' })

    await userEvent.click(screen.getByRole('button', { name: 'Create incident' }))

    expect(await screen.findByText('Title must be at least 3 characters')).toBeInTheDocument()
    expect(screen.getByText('Choose a priority')).toBeInTheDocument()
    expect(screen.getByText('Affected system is required')).toBeInTheDocument()
    expect(screen.getByLabelText('Title')).toHaveAttribute('aria-invalid', 'true')
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('rejects future times and a detection before the start', async () => {
    const fetchMock = mockCreate()
    renderWithProviders(<App />, { route: '/incidents/new' })
    await fillRequiredFields()

    setTime('Started (your local time)', '2099-01-01T10:00')
    await userEvent.click(screen.getByRole('button', { name: 'Create incident' }))
    expect(await screen.findByText('Cannot be in the future')).toBeInTheDocument()

    setTime('Started (your local time)', '2026-11-28T10:00')
    setTime('Detected (your local time)', '2026-11-28T09:00')
    expect(await screen.findByText('Cannot be before the start time')).toBeInTheDocument()
    expect(screen.queryByText('Cannot be in the future')).not.toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('sends the cleaned-up values and opens the new incident', async () => {
    const fetchMock = mockCreate()
    renderWithProviders(<App />, { route: '/incidents/new' })
    await fillRequiredFields()
    await userEvent.selectOptions(screen.getByLabelText('Category'), 'network')
    setTime('Started (your local time)', '2026-11-28T10:02')

    await userEvent.click(screen.getByRole('button', { name: 'Create incident' }))

    expect(await screen.findByRole('heading', { name: makeIncident().title })).toBeInTheDocument()
    expect(location()).toBe('/incidents/7')
    expect(sentBodies(fetchMock, 'POST')).toEqual([
      {
        title: 'Card payments declined',
        description: '',
        priority: 'P2',
        category: 'network',
        affected_system: 'Payment gateway',
        environment: 'production',
        started_at: new Date('2026-11-28T10:02').toISOString(),
        detected_at: null,
      },
    ])
  })

  it("shows the backend's validation error next to the field", async () => {
    mockCreate(() =>
      jsonResponse(
        {
          detail: [{ type: 'rule_violation', loc: ['body', 'title'], msg: 'Title is not allowed' }],
        },
        422,
      ),
    )
    renderWithProviders(<App />, { route: '/incidents/new' })
    await fillRequiredFields()

    await userEvent.click(screen.getByRole('button', { name: 'Create incident' }))

    expect(await screen.findByText('Title is not allowed')).toBeInTheDocument()
    expect(location()).toBe('/incidents/new')
  })

  it('shows other server errors above the buttons', async () => {
    mockCreate(() => new Response('Bad gateway', { status: 502 }))
    renderWithProviders(<App />, { route: '/incidents/new' })
    await fillRequiredFields()

    await userEvent.click(screen.getByRole('button', { name: 'Create incident' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('failed with HTTP 502')
  })
})
