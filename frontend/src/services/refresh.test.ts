import { afterEach, describe, expect, it, vi } from 'vitest'

import { jsonResponse, mockBackend } from '../test/render'
import { fetchIncidents } from './api'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('an expired access token (IIAPP-6)', () => {
  it('is renewed once with the refresh cookie, then the request is repeated', async () => {
    let signedIn = false
    const fetchMock = mockBackend((url) => {
      if (url.pathname === '/api/auth/refresh') {
        signedIn = true
        return jsonResponse({ id: 1 })
      }
      if (!signedIn) return jsonResponse({ detail: 'Sign in first.' }, 401)
      return jsonResponse({ items: [], total: 0, limit: 20, offset: 0 })
    })

    // Two calls at once share one refresh: a refresh token works only once.
    await Promise.all([fetchIncidents({}), fetchIncidents({})])

    const paths = fetchMock.mock.calls.map(([input]) => String(input).split('?')[0])
    expect(paths.filter((path) => path === '/api/auth/refresh')).toHaveLength(1)
    expect(paths.filter((path) => path === '/api/incidents')).toHaveLength(4)
  })

  it('gives up with the 401 when the refresh is refused', async () => {
    mockBackend(() => jsonResponse({ detail: 'Sign in first.' }, 401))
    await expect(fetchIncidents({})).rejects.toMatchObject({ status: 401 })
  })
})
