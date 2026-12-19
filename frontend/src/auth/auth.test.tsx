import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import App from '../App'
import { makeIncident } from '../test/fixtures'
import {
  jsonResponse,
  mockBackend,
  renderWithProviders,
  sentBodies,
  signedInAs,
} from '../test/render'
import type { ManagedUser } from '../types/auth'
import { roleHas, safeNext } from './auth'

const location = () => screen.getByTestId('location').textContent

const LIST = { items: [makeIncident()], total: 1, page: 1, page_size: 20 }

/** A fake backend with one incident; `extra` answers anything else first. */
function mockApp(extra: (url: URL, init: RequestInit) => Response | undefined = () => undefined) {
  return mockBackend((url, init) => {
    const answer = extra(url, init)
    if (answer) return answer
    if (url.pathname === '/api/incidents') return jsonResponse(LIST)
    if (url.pathname === '/api/incidents/1') return jsonResponse(makeIncident())
    return jsonResponse([])
  })
}

function headerOf(init: RequestInit | undefined, name: string): string | undefined {
  return (init?.headers as Record<string, string> | undefined)?.[name]
}

describe('safeNext and roleHas', () => {
  it('only follows paths inside the app', () => {
    expect(safeNext('/incidents/7?tab=logs')).toBe('/incidents/7?tab=logs')
    expect(safeNext(null)).toBe('/incidents')
    expect(safeNext('https://evil.example')).toBe('/incidents')
    expect(safeNext('//evil.example')).toBe('/incidents')
    expect(safeNext('/login?next=/x')).toBe('/incidents')
  })

  it('orders the roles viewer < engineer < lead < admin', () => {
    expect(roleHas('admin', 'user:manage')).toBe(true)
    expect(roleHas('engineer', 'incident:write')).toBe(true)
    expect(roleHas('viewer', 'incident:write')).toBe(false)
    expect(roleHas('engineer', 'action:approve')).toBe(false)
    expect(roleHas('lead', 'action:approve')).toBe(true)
    expect(roleHas('lead', 'user:manage')).toBe(false)
    expect(roleHas('lead', 'eval:run')).toBe(true)
    expect(roleHas('engineer', 'eval:run')).toBe(false)
  })
})

describe('signing in', () => {
  it('sends a signed-out visitor to the sign-in page, then back where they were going', async () => {
    const fetchMock = mockApp((url) => {
      if (url.pathname === '/api/auth/me') return jsonResponse({ auth_enabled: true, user: null })
      if (url.pathname === '/api/auth/login') {
        return jsonResponse(signedInAs('engineer').user)
      }
      return undefined
    })
    renderWithProviders(<App />, { route: '/incidents/1', me: null })

    expect(
      await screen.findByRole('heading', { name: 'Sign in to Incident Intelligence' }),
    ).toBeVisible()
    expect(location()).toBe('/login?next=%2Fincidents%2F1')
    // It first tried to renew an expired sign-in with the refresh cookie (IIAPP-6).
    expect(fetchMock.mock.calls.some(([input]) => String(input) === '/api/auth/refresh')).toBe(true)

    await userEvent.type(screen.getByLabelText('Email'), ' engineer@example.test ')
    await userEvent.type(screen.getByLabelText('Password'), 'a long fictional pass')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))

    expect(await screen.findByRole('heading', { name: makeIncident().title })).toBeVisible()
    expect(location()).toBe('/incidents/1')
    expect(sentBodies(fetchMock, 'POST')).toEqual([
      { email: 'engineer@example.test', password: 'a long fictional pass' },
    ])
    // The CSRF guard: every write carries X-Requested-With.
    const login = fetchMock.mock.calls.find(([input]) => String(input) === '/api/auth/login')
    expect(headerOf(login?.[1], 'X-Requested-With')).toBe('Incident Intelligence')
    expect(screen.getByRole('link', { name: 'Test engineer' })).toBeVisible()
  })

  it('shows the server refusal and stays on the page', async () => {
    mockApp((url) => {
      if (url.pathname === '/api/auth/me') return jsonResponse({ auth_enabled: true, user: null })
      if (url.pathname === '/api/auth/login') {
        return jsonResponse({ detail: 'Wrong email or password.' }, 401)
      }
      return undefined
    })
    renderWithProviders(<App />, { route: '/login', me: null })

    await userEvent.type(await screen.findByLabelText('Email'), 'someone@example.test')
    await userEvent.type(screen.getByLabelText('Password'), 'not the password')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))

    expect(await screen.findByText('Wrong email or password.')).toBeVisible()
    expect(location()).toBe('/login')
  })

  it('explains how to create the first admin on a fresh install', async () => {
    mockApp()
    renderWithProviders(<App />, {
      route: '/login',
      me: { auth_enabled: true, user: null, needs_first_admin: true },
    })
    expect(screen.getByRole('note')).toHaveTextContent('No users yet')
    expect(screen.getByText(/^docker compose exec backend/)).toBeVisible()
  })

  it('checks the form before sending anything', async () => {
    const fetchMock = mockApp()
    renderWithProviders(<App />, { route: '/login', me: { auth_enabled: true, user: null } })

    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))

    expect(await screen.findAllByRole('alert')).not.toHaveLength(0)
    expect(sentBodies(fetchMock, 'POST')).toEqual([])
  })

  it('skips the sign-in page when sign-in is off', async () => {
    mockApp()
    renderWithProviders(<App />, { route: '/login' })
    expect(await screen.findByText(makeIncident().title)).toBeVisible()
    expect(location()).toBe('/incidents')
  })

  it('signs out and returns to the sign-in page', async () => {
    const fetchMock = mockApp((url) => {
      if (url.pathname === '/api/auth/logout') return new Response(null, { status: 204 })
      return undefined
    })
    renderWithProviders(<App />, { route: '/incidents', me: signedInAs('engineer') })

    await userEvent.click(await screen.findByRole('button', { name: 'Sign out' }))

    expect(
      await screen.findByRole('heading', { name: 'Sign in to Incident Intelligence' }),
    ).toBeVisible()
    const logout = fetchMock.mock.calls.find(([input]) => String(input) === '/api/auth/logout')
    expect(headerOf(logout?.[1], 'X-Requested-With')).toBe('Incident Intelligence')
  })
})

describe('what each role sees', () => {
  it('a viewer reads, with a note, and gets no buttons that change things', async () => {
    mockApp()
    renderWithProviders(<App />, { route: '/incidents', me: signedInAs('viewer') })

    expect(await screen.findByText(makeIncident().title)).toBeVisible()
    expect(screen.getByRole('note')).toHaveTextContent('read-only access')
    expect(screen.queryByRole('link', { name: /New incident/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Users' })).not.toBeInTheDocument()
  })

  it('a viewer sees an incident without Edit', async () => {
    mockApp()
    renderWithProviders(<App />, { route: '/incidents/1', me: signedInAs('viewer') })
    expect(await screen.findByRole('heading', { name: makeIncident().title })).toBeVisible()
    expect(screen.queryByRole('link', { name: 'Edit' })).not.toBeInTheDocument()
  })

  it('an engineer can create and edit incidents, but has no Users page', async () => {
    mockApp()
    renderWithProviders(<App />, { route: '/incidents', me: signedInAs('engineer') })

    expect(await screen.findByRole('link', { name: /New incident/ })).toBeVisible()
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Users' })).not.toBeInTheDocument()
  })

  it('an admin has the Users and Evaluation pages in the navigation', async () => {
    mockApp()
    renderWithProviders(<App />, { route: '/incidents', me: signedInAs('admin') })
    expect(await screen.findByRole('link', { name: 'Users' })).toBeVisible()
    expect(screen.getByRole('link', { name: 'Evaluation' })).toBeVisible()
  })

  it('a lead has the Evaluation page but not the Users page (IIAPP-10)', async () => {
    mockApp()
    renderWithProviders(<App />, { route: '/incidents', me: signedInAs('lead') })
    expect(await screen.findByRole('link', { name: 'Evaluation' })).toBeVisible()
    expect(screen.queryByRole('link', { name: 'Users' })).not.toBeInTheDocument()
  })

  it.each([
    ['/incidents/new', 'create incidents'],
    ['/incidents/1/edit', 'edit incidents'],
  ])('a viewer who opens %s gets an explanation, not a form (IIAPP-10)', async (route, what) => {
    mockApp()
    renderWithProviders(<App />, { route, me: signedInAs('viewer') })
    expect(await screen.findByRole('alert')).toHaveTextContent(`Your role (viewer) can't ${what}`)
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  })

  it('an engineer opens the New incident form', async () => {
    mockApp()
    renderWithProviders(<App />, { route: '/incidents/new', me: signedInAs('engineer') })
    expect(await screen.findByRole('heading', { name: 'New incident' })).toBeVisible()
  })
})

describe('UsersPage', () => {
  const USERS: ManagedUser[] = [
    {
      id: 1,
      email: 'admin@example.test',
      display_name: 'Test admin',
      role: 'admin',
      is_active: true,
      created_at: '2026-12-01T09:00:00Z',
      last_login_at: '2026-12-06T09:00:00Z',
    },
    {
      id: 2,
      email: 'ana@example.test',
      display_name: 'Ana',
      role: 'viewer',
      is_active: true,
      created_at: '2026-12-01T09:00:00Z',
      last_login_at: null,
    },
  ]

  function mockUsers() {
    let users = USERS
    return mockApp((url, init) => {
      if (url.pathname === '/api/users/2' && init.method === 'PATCH') {
        const changes = JSON.parse(String(init.body)) as Partial<ManagedUser>
        users = users.map((user) => (user.id === 2 ? { ...user, ...changes } : user))
        return jsonResponse(users[1])
      }
      if (url.pathname === '/api/users') return jsonResponse(users)
      return undefined
    })
  }

  it('lists users and changes a role', async () => {
    const fetchMock = mockUsers()
    renderWithProviders(<App />, { route: '/users', me: signedInAs('admin') })

    const row = (await screen.findByText('ana@example.test')).closest('tr')!
    expect(within(row).getByText('Never')).toBeVisible()
    expect(screen.getByText('(you)')).toBeVisible()

    await userEvent.selectOptions(screen.getByLabelText('Role of ana@example.test'), 'engineer')

    await waitFor(() => expect(sentBodies(fetchMock, 'PATCH')).toEqual([{ role: 'engineer' }]))
    await waitFor(() =>
      expect(screen.getByLabelText('Role of ana@example.test')).toHaveValue('engineer'),
    )
  })

  it('deactivates a user', async () => {
    const fetchMock = mockUsers()
    renderWithProviders(<App />, { route: '/users', me: signedInAs('admin') })

    const row = (await screen.findByText('ana@example.test')).closest('tr')!
    await userEvent.click(within(row).getByRole('button', { name: 'Deactivate' }))

    await waitFor(() => expect(sentBodies(fetchMock, 'PATCH')).toEqual([{ is_active: false }]))
    expect(await within(row).findByText('Deactivated')).toBeVisible()
  })

  it('tells a non-admin that only admins manage users', async () => {
    const fetchMock = mockUsers()
    renderWithProviders(<App />, { route: '/users', me: signedInAs('engineer') })
    expect(await screen.findByText('Only admins can manage users.')).toBeVisible()
    expect(fetchMock.mock.calls.map(([input]) => String(input))).not.toContain('/api/users')
  })
})

describe('AccountPage', () => {
  it('changes your own password, then asks you to sign in again', async () => {
    const fetchMock = mockApp((url) => {
      if (url.pathname === '/api/auth/password') return new Response(null, { status: 204 })
      return undefined
    })
    renderWithProviders(<App />, { route: '/account', me: signedInAs('viewer') })

    expect(await screen.findByText('viewer@example.test')).toBeVisible()
    await userEvent.type(screen.getByLabelText('Current password'), 'the old fictional one')
    await userEvent.type(screen.getByLabelText('New password (12+ characters)'), 'short')
    await userEvent.type(screen.getByLabelText('New password again'), 'short')
    await userEvent.click(screen.getByRole('button', { name: 'Change password' }))
    expect(await screen.findByText('Use at least 12 characters')).toBeVisible()
    expect(sentBodies(fetchMock, 'POST')).toEqual([])

    for (const label of ['New password (12+ characters)', 'New password again']) {
      await userEvent.clear(screen.getByLabelText(label))
      await userEvent.type(screen.getByLabelText(label), 'a brand new fictional pass')
    }
    await userEvent.click(screen.getByRole('button', { name: 'Change password' }))

    expect(
      await screen.findByRole('heading', { name: 'Sign in to Incident Intelligence' }),
    ).toBeVisible()
    expect(sentBodies(fetchMock, 'POST')).toEqual([
      { current_password: 'the old fictional one', new_password: 'a brand new fictional pass' },
    ])
  })
})
