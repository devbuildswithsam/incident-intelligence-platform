import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../App'
import {
  jsonResponse,
  mockBackend,
  renderWithProviders,
  sentBodies,
  signedInAs,
} from '../test/render'
import type { ApiToken } from '../types/auth'

const SECRET = 'opk_FictionalTokenForTests_0123456789abcdefghijk'

function token(overrides: Partial<ApiToken> = {}): ApiToken {
  return {
    id: 1,
    name: 'CI',
    prefix: 'opk_Fict',
    created_at: '2026-12-06T10:00:00Z',
    expires_at: '2027-03-06T10:00:00Z',
    last_used_at: null,
    revoked_at: null,
    active: true,
    scopes: ['incident:read', 'knowledge:read'],
    ...overrides,
  }
}

/** A fake backend that keeps a list of tokens. */
function mockTokens(initial: ApiToken[] = []) {
  let tokens = initial
  return mockBackend((url, init) => {
    if (url.pathname === '/api/auth/tokens' && init.method === 'POST') {
      const body = JSON.parse(String(init.body)) as { name: string }
      const created = token({ id: 9, name: body.name })
      tokens = [created, ...tokens]
      return jsonResponse({ ...created, token: SECRET }, 201)
    }
    const revoke = url.pathname.match(/^\/api\/auth\/tokens\/(\d+)$/)
    if (revoke && init.method === 'DELETE') {
      tokens = tokens.map((t) =>
        t.id === Number(revoke[1])
          ? { ...t, active: false, revoked_at: '2026-12-06T11:00:00Z' }
          : t,
      )
      return jsonResponse(tokens.find((t) => t.id === Number(revoke[1])))
    }
    if (url.pathname === '/api/auth/tokens') return jsonResponse(tokens)
    return jsonResponse([])
  })
}

afterEach(() => vi.restoreAllMocks())

describe('My API tokens', () => {
  it('creates a token and shows it once', async () => {
    const fetchMock = mockTokens()
    renderWithProviders(<App />, { route: '/account', me: signedInAs('engineer') })

    expect(await screen.findByText('No tokens yet.')).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Create token' }))
    expect(screen.getByText(/Give the token a name/)).toBeVisible()
    expect(sentBodies(fetchMock, 'POST')).toEqual([])

    await userEvent.type(screen.getByLabelText('Token name'), ' Claude Desktop ')
    await userEvent.selectOptions(screen.getByLabelText('Expires after'), 'Never')
    // Read-only by default (IIAPP-6); an engineer may add their own permissions,
    // but can't even pick ones their role lacks.
    expect(screen.getByRole('checkbox', { name: 'incident:read' })).toBeChecked()
    expect(screen.queryByRole('checkbox', { name: 'user:manage' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('checkbox', { name: 'incident:write' }))
    await userEvent.click(screen.getByRole('button', { name: 'Create token' }))

    expect(await screen.findByLabelText('New token')).toHaveTextContent(SECRET)
    expect(sentBodies(fetchMock, 'POST')).toEqual([
      {
        name: 'Claude Desktop',
        expires_in_days: null,
        scopes: ['incident:read', 'knowledge:read', 'incident:write'],
      },
    ])
    const row = (await screen.findByRole('cell', { name: 'Claude Desktop' })).closest('tr')!
    expect(within(row).getByText('opk_Fict…')).toBeVisible()

    await userEvent.click(screen.getByRole('button', { name: "I've copied it" }))
    expect(screen.queryByText(SECRET)).not.toBeInTheDocument()
  })

  it('revokes a token after confirming', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const fetchMock = mockTokens([token()])
    renderWithProviders(<App />, { route: '/account', me: signedInAs('viewer') })

    const row = (await screen.findByRole('cell', { name: 'CI' })).closest('tr')!
    await userEvent.click(within(row).getByRole('button', { name: 'Revoke' }))

    expect(await within(row).findByText('Revoked')).toBeVisible()
    expect(within(row).queryByRole('button', { name: 'Revoke' })).not.toBeInTheDocument()
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([input, init]) => String(input) === '/api/auth/tokens/1' && init?.method === 'DELETE',
        ),
      ).toBe(true),
    )
  })

  it('keeps a token when the confirmation is cancelled', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(false)
    const fetchMock = mockTokens([token()])
    renderWithProviders(<App />, { route: '/account', me: signedInAs('engineer') })

    await userEvent.click(await screen.findByRole('button', { name: 'Revoke' }))
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'DELETE')).toBe(false)
  })
})
