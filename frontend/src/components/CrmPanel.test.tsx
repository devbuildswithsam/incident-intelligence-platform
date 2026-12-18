import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../App'
import { makeIncident } from '../test/fixtures'
import { jsonResponse, mockBackend, renderWithProviders } from '../test/render'
import type { Integration, McpToolCall } from '../types/mcp'

const CRM_OK: Integration = {
  name: 'crm',
  mode: 'mock',
  state: 'ok',
  detail: 'Mock CRM',
  missing: [],
  operations: [],
}

function call(id: number, tool: string, result: unknown, extra: Partial<McpToolCall> = {}) {
  return {
    id,
    evidence_id: `EV-TOOL-${id}`,
    created_at: '2026-12-05T10:00:00Z',
    transport: 'rest',
    server: 'crm',
    tool,
    access: 'read',
    arguments: {},
    status: 'succeeded',
    error: null,
    result: typeof result === 'string' ? result : JSON.stringify(result),
    truncated: false,
    duration_ms: 1,
    actor: 'engineer',
    investigation_id: null,
    action_id: null,
    ...extra,
  } satisfies McpToolCall
}

const CALLS: McpToolCall[] = [
  call(61, 'lookup_order', {
    order: {
      id: 'ORD-5530001',
      status: 'payment_failed',
      total: 1200,
      currency: 'INR',
      channel: 'pos',
      store: 'Store 112 Pune',
    },
    customer: { id: 'CUST-1001', segment: 'retail', tier: 'gold' },
    transactions: [
      {
        id: 'TXN-5530001-1',
        method: 'card',
        amount: 1200,
        currency: 'INR',
        status: 'failed',
        failure_reason: 'payment gateway timeout after 30 s',
      },
    ],
  }),
  call(62, 'lookup_customer', {
    customer: { id: 'CUST-1004', segment: 'business', tier: 'platinum' },
    order_count: 1,
    contact_count: 2,
    recent_orders: [{ id: 'ORD-5530004', status: 'payment_failed', channel: 'pos' }],
  }),
  call(63, 'lookup_order', null, {
    status: 'failed',
    error: 'No order ORD-1234567 in the CRM (mock).',
    result: null,
  }),
]

function backend(integrations: Integration[], calls: McpToolCall[] = CALLS) {
  return mockBackend((url, init) => {
    if (url.pathname === '/api/incidents/1') return jsonResponse(makeIncident())
    if (url.pathname === '/api/integrations') return jsonResponse(integrations)
    if (url.pathname === '/api/incidents/1/integrations/crm' && init.method === 'POST') {
      return jsonResponse(calls)
    }
    return jsonResponse([])
  })
}

afterEach(() => vi.unstubAllGlobals())

describe('CRM context on the incident page', () => {
  it('shows orders, payments and customers on request', async () => {
    backend([CRM_OK])
    renderWithProviders(<App />, { route: '/incidents/1' })

    const panel = await screen.findByRole('region', { name: 'Customers and orders (CRM)' })
    expect(panel).toHaveTextContent('fictional mock CRM')
    await userEvent.click(
      within(panel).getByRole('button', { name: 'Look up orders and customers' }),
    )

    expect(await within(panel).findByRole('heading', { name: 'Order ORD-5530001' })).toBeVisible()
    expect(panel).toHaveTextContent('payment_failed · 1200 INR · pos · Store 112 Pune')
    expect(panel).toHaveTextContent('Customer CUST-1001: retail · gold')
    const payments = within(panel).getByRole('list', { name: 'Payments of ORD-5530001' })
    expect(payments).toHaveTextContent('card · 1200 INR · failed · payment gateway timeout')
    expect(within(panel).getByRole('heading', { name: 'Customer CUST-1004' })).toBeVisible()
    expect(panel).toHaveTextContent('business · platinum · 1 order(s) · 2 contact(s)')
    expect(panel).toHaveTextContent('Recorded as EV-TOOL-62')
    expect(within(panel).getByRole('alert')).toHaveTextContent('lookup_order failed: No order')
  })

  it('says when the incident names no orders or customers', async () => {
    backend([CRM_OK], [])
    renderWithProviders(<App />, { route: '/incidents/1' })
    const panel = await screen.findByRole('region', { name: 'Customers and orders (CRM)' })
    await userEvent.click(
      within(panel).getByRole('button', { name: 'Look up orders and customers' }),
    )
    expect(await within(panel).findByText(/No order or customer references/)).toBeVisible()
  })

  it('is hidden when the CRM is off', async () => {
    backend([{ ...CRM_OK, mode: 'off', state: 'off' }])
    renderWithProviders(<App />, { route: '/incidents/1' })
    await screen.findByRole('region', { name: 'Similar incidents' })
    expect(screen.queryByRole('region', { name: 'Customers and orders (CRM)' })).toBeNull()
  })
})
