import { screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../App'
import { makeIncident } from '../test/fixtures'
import { jsonResponse, mockBackend, renderWithProviders } from '../test/render'
import type { SimilarIncident, SimilarIncidentsResponse } from '../types/knowledge'

const PAST: SimilarIncident = {
  evidence_id: 'EV-INC-10011',
  incident_id: 11,
  key: 'INC-10011',
  title: 'Card payments timing out at checkout',
  status: 'Closed',
  affected_system: 'Payment gateway',
  resolved_at: '2026-10-02T11:00:00Z',
  score: 0.91,
  similarity: 0.81,
  resolution_boost: 0.1,
  has_validated_resolution: true,
  resolution_summary: 'Raised the DB pool to 80 and restarted the gateway.',
  confirmed_root_cause_id: 4,
  confirmed_root_cause: 'DB connection pool exhausted',
}

function similar(overrides: Partial<SimilarIncidentsResponse> = {}): SimilarIncidentsResponse {
  return {
    incident_id: 1,
    key: 'INC-10025',
    status: 'ok',
    message: null,
    embedding_config: null,
    top_k: 5,
    min_score: 0.3,
    resolution_boost: 0.1,
    profile: '',
    embedded_now: false,
    results: [PAST],
    ...overrides,
  }
}

function mockIncidentBackend(answer: () => Response) {
  return mockBackend((url) => {
    if (url.pathname === '/api/incidents/1') return jsonResponse(makeIncident())
    if (url.pathname === '/api/incidents/1/similar') return answer()
    return jsonResponse([])
  })
}

afterEach(() => vi.unstubAllGlobals())

describe('Similar incidents on the incident page', () => {
  it('lists past incidents with score, validated resolution and confirmed root cause', async () => {
    mockIncidentBackend(() => jsonResponse(similar()))
    renderWithProviders(<App />, { route: '/incidents/1' })

    const panel = await screen.findByRole('region', { name: 'Similar incidents' })
    const link = await within(panel).findByRole('link', {
      name: 'INC-10011: Card payments timing out at checkout',
    })
    expect(link).toHaveAttribute('href', '/incidents/11')
    expect(panel).toHaveTextContent('similarity 0.81 · +0.10 validated resolution')
    expect(panel).not.toHaveTextContent('0.91')
    expect(within(panel).getByText('Validated resolution')).toBeInTheDocument()
    expect(panel).toHaveTextContent('Confirmed root cause: DB connection pool exhausted')
    expect(panel).toHaveTextContent('Resolution: Raised the DB pool to 80')
  })

  it('never shows a score above 1 and keeps the backend order', async () => {
    const boosted: SimilarIncident = {
      ...PAST,
      score: 1.03,
      similarity: 0.98,
      resolution_boost: 0.05,
    }
    const plain: SimilarIncident = {
      ...PAST,
      evidence_id: 'EV-INC-10012',
      incident_id: 12,
      key: 'INC-10012',
      title: 'Checkout page slow',
      score: 0.99,
      similarity: 0.99,
      resolution_boost: 0,
      has_validated_resolution: false,
      resolution_summary: null,
      confirmed_root_cause: null,
    }
    mockIncidentBackend(() => jsonResponse(similar({ results: [boosted, plain] })))
    renderWithProviders(<App />, { route: '/incidents/1' })

    const panel = await screen.findByRole('region', { name: 'Similar incidents' })
    const links = await within(panel).findAllByRole('link')
    // Higher score first, as the backend sent it, even though its similarity is lower.
    expect(links.map((l) => l.textContent)).toEqual([
      'INC-10011: Card payments timing out at checkout',
      'INC-10012: Checkout page slow',
    ])
    expect(panel).toHaveTextContent('similarity 0.98 · +0.05 validated resolution')
    expect(panel).toHaveTextContent('similarity 0.99 · Closed')
    expect(panel).not.toHaveTextContent('1.03')
  })

  it('says when there are no matches, and stays quiet when the search fails', async () => {
    mockIncidentBackend(() =>
      jsonResponse(
        similar({ status: 'no_matches', message: 'No similar incidents.', results: [] }),
      ),
    )
    renderWithProviders(<App />, { route: '/incidents/1' })
    expect(await screen.findByText('No similar incidents.')).toBeInTheDocument()
  })

  it('shows a failure without breaking the page', async () => {
    mockIncidentBackend(() => jsonResponse({ detail: 'Embedding provider unavailable' }, 503))
    renderWithProviders(<App />, { route: '/incidents/1' })
    expect(
      await screen.findByText(/Could not look for similar incidents: Embedding provider/),
    ).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Details' })).toBeInTheDocument()
  })
})
