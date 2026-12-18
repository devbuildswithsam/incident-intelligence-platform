import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { HealthResponse } from '../services/api'
import { StatusPage } from './StatusPage'

// Helpers that replace the browser's fetch() with a fake for one test.
// (vite.config.ts sets unstubGlobals, so the real fetch comes back afterwards.)
function json(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  })
}

// The page also asks for the MCP servers (OPS-70) and the integrations
// (OPS-75): none configured here.
function mockHealth(body: HealthResponse) {
  const fetchMock = vi.fn((path: string) =>
    Promise.resolve(
      path === '/api/mcp/servers' || path === '/api/integrations' ? json([]) : json(body),
    ),
  )
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function mockNetworkFailure() {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
}

describe('StatusPage', () => {
  it('shows a loading message, then API and database ok', async () => {
    const fetchMock = mockHealth({ status: 'ok', version: '0.1.0', database: 'ok' })

    render(<StatusPage />)

    expect(screen.getByRole('status')).toHaveTextContent('Checking')
    expect(await screen.findByText('v0.1.0')).toBeInTheDocument()
    expect(screen.getAllByText('ok')).toHaveLength(3) // API, database, overall
    expect(fetchMock).toHaveBeenCalledWith('/api/health', expect.anything())
  })

  it('shows the database as unavailable and the overall status as degraded', async () => {
    mockHealth({ status: 'degraded', version: '0.1.0', database: 'unavailable' })

    render(<StatusPage />)

    expect(await screen.findByText('unavailable')).toBeInTheDocument()
    expect(screen.getByText('degraded')).toBeInTheDocument()
  })

  it('shows an error when the backend cannot be reached', async () => {
    mockNetworkFailure()

    render(<StatusPage />)

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Cannot reach the backend')
    expect(alert).toHaveTextContent('Failed to fetch')
  })

  it('shows an error for a non-2xx HTTP response', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('oops', { status: 502 })))

    render(<StatusPage />)

    expect(await screen.findByRole('alert')).toHaveTextContent('HTTP 502')
  })

  it('checks again when Refresh is clicked', async () => {
    const fetchMock = mockHealth({ status: 'ok', version: '0.1.0', database: 'ok' })
    render(<StatusPage />)
    await screen.findByText('v0.1.0')

    // A fresh Response per call: a Response body can only be read once.
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({ status: 'degraded', version: '0.1.0', database: 'unavailable' }),
      ),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Refresh' }))

    expect(await screen.findByText('unavailable')).toBeInTheDocument()
    const healthCalls = fetchMock.mock.calls.filter(([path]) => path === '/api/health')
    expect(healthCalls).toHaveLength(2)
  })
})
