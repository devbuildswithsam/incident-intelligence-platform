// Test helpers: render with the same providers as main.tsx, but with a
// MemoryRouter (a URL kept in memory, starting at `route`) and a fresh
// QueryClient per test, so cached data never leaks between tests.

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import type { ReactElement } from 'react'
import { MemoryRouter } from 'react-router'
import { vi } from 'vitest'

import { ME_KEY } from '../auth/auth'
import type { Me, Role } from '../types/auth'
import { LocationDisplay } from './LocationDisplay'

/** Sign-in off: what every test before OPS-87 assumed. */
export const AUTH_OFF: Me = { auth_enabled: false, user: null }

/** Sign-in on, with a fictional user of `role` signed in. */
export function signedInAs(role: Role): Me {
  return {
    auth_enabled: true,
    user: { id: 1, email: `${role}@example.test`, display_name: `Test ${role}`, role },
  }
}

interface RenderOptions {
  route?: string
  staleTime?: number
  /** The cached answer of GET /api/auth/me; `null` to let the app fetch it. */
  me?: Me | null
}

export function renderWithProviders(
  ui: ReactElement,
  { route = '/', staleTime = 0, me = AUTH_OFF }: RenderOptions = {},
) {
  const queryClient = new QueryClient({
    // No retries in tests: an error should show immediately. `staleTime` like
    // the app's (30 s) lets a test check that a change refreshes cached data.
    defaultOptions: { queries: { retry: false, staleTime } },
  })
  // Who is signed in is known up front, so tests that count requests don't see
  // an extra GET /api/auth/me (it stays fresh for a minute, see useMeQuery).
  if (me) queryClient.setQueryData(ME_KEY, me)
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[route]}>
        {ui}
        <LocationDisplay />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

export function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

/**
 * Replace fetch() with a fake backend. `handler` gets the requested URL and the
 * request options (method, body) and returns a Response. Returns the mock, so
 * tests can inspect the calls.
 */
export function mockBackend(
  handler: (url: URL, init: RequestInit) => Response | Promise<Response>,
) {
  const fetchMock = vi.fn((input: RequestInfo | URL, init: RequestInit = {}) =>
    Promise.resolve(handler(new URL(String(input), 'http://localhost'), init)),
  )
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

/** All URLs requested so far (path + query), e.g. "/api/incidents?status=New". */
export function requestedUrls(fetchMock: ReturnType<typeof mockBackend>): string[] {
  return fetchMock.mock.calls.map(([input]) => String(input))
}

/** The JSON bodies sent with `method` (e.g. "POST"), in order; calls without a body are left out. */
export function sentBodies(fetchMock: ReturnType<typeof mockBackend>, method: string): unknown[] {
  return fetchMock.mock.calls
    .filter(([, init]) => init?.method === method && init.body !== undefined)
    .map(([, init]) => JSON.parse(String(init?.body)) as unknown)
}
