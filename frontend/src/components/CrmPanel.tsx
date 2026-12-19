import { Can } from '../auth/Can'
import { useIncidentReads, useIntegrations } from '../hooks/useIntegrations'
import type { McpToolCall } from '../types/mcp'
import { formatTime } from '../utils/format'

// "Customers and orders (CRM)" (OPS-81): the orders and customers this
// incident names (ORD-…, CUST-… in its title, description or logs), on
// request. Only allowlisted fields come back, never names, emails or phones.
// Each lookup is recorded and citable (EV-TOOL-…), like an investigation's.

type Fields = Record<string, string | number | undefined>
interface OrderAnswer {
  order: Fields
  customer?: Fields
  transactions?: Fields[]
}
interface CustomerAnswer {
  customer: Fields
  order_count?: number
  contact_count?: number // HubSpot (OPS-82): how many contacts, never who
  recent_orders?: Fields[]
}

function parse<T>(call: McpToolCall): T | null {
  if (!call.result) return null
  try {
    return JSON.parse(call.result) as T
  } catch {
    return null
  }
}

/** "status · 1200 INR · pos · Store 112 Pune", skipping what's missing. */
function describe(fields: Fields, keys: string[]): string {
  return keys
    .map((key) => {
      const value = fields[key]
      if (value === undefined || value === '') return null
      if (key === 'total' || key === 'amount') return `${value} ${fields.currency ?? ''}`.trim()
      if (key === 'created_at' || key === 'time') return formatTime(String(value))
      return String(value)
    })
    .filter(Boolean)
    .join(' · ')
}

export function CrmPanel({ incidentId }: { incidentId: number }) {
  const integrations = useIntegrations()
  const lookup = useIncidentReads(incidentId, 'crm')
  const crm = Array.isArray(integrations.data)
    ? integrations.data.find((item) => item.name === 'crm')
    : undefined
  if (!crm || crm.state !== 'ok') return null

  return (
    <section className="similar-incidents" aria-label="Customers and orders (CRM)">
      <h2>Customers and orders (CRM)</h2>
      <p className="muted">
        Orders and customers named in this incident or its logs (
        {crm.mode === 'mock' ? 'fictional mock CRM' : 'your CRM'}). Personal details are never
        fetched.
      </p>
      <Can permission="tool:call">
        <button
          type="button"
          className="button--secondary"
          onClick={() => lookup.mutate()}
          disabled={lookup.isPending}
        >
          {lookup.isPending
            ? 'Asking the CRM…'
            : lookup.data
              ? 'Look up again'
              : 'Look up orders and customers'}
        </button>
      </Can>
      {lookup.isError && (
        <p role="alert" className="form-error">
          Couldn't ask the CRM: {lookup.error.message}
        </p>
      )}
      {lookup.data?.length === 0 && (
        <p className="muted">
          No order or customer references (like ORD-1234567 or CUST-1001) in this incident or its
          logs.
        </p>
      )}
      {lookup.data?.map((call) => (
        <CrmResult key={call.id} call={call} />
      ))}
    </section>
  )
}

function CrmResult({ call }: { call: McpToolCall }) {
  if (call.status !== 'succeeded') {
    return (
      <p role="alert" className="form-error">
        {call.tool} {call.status}: {call.error}
      </p>
    )
  }
  const label = <p className="muted">Recorded as {call.evidence_id}.</p>
  if (call.tool === 'lookup_order') {
    const answer = parse<OrderAnswer>(call)
    if (!answer?.order) return <Raw call={call} />
    return (
      <div>
        <h3>Order {answer.order.id}</h3>
        {label}
        <p>{describe(answer.order, ['status', 'total', 'channel', 'store', 'created_at'])}</p>
        {answer.customer && (
          <p>
            Customer {answer.customer.id}:{' '}
            {describe(answer.customer, ['segment', 'tier', 'region', 'account_status'])}
          </p>
        )}
        {answer.transactions && answer.transactions.length > 0 && (
          <ul className="report__list" aria-label={`Payments of ${answer.order.id}`}>
            {answer.transactions.map((payment) => (
              <li key={String(payment.id)}>
                {describe(payment, ['time', 'method', 'amount', 'status', 'failure_reason'])}
              </li>
            ))}
          </ul>
        )}
      </div>
    )
  }
  if (call.tool === 'lookup_customer') {
    const answer = parse<CustomerAnswer>(call)
    if (!answer?.customer) return <Raw call={call} />
    return (
      <div>
        <h3>Customer {answer.customer.id}</h3>
        {label}
        <p>
          {describe(answer.customer, ['segment', 'tier', 'region', 'account_status'])}
          {answer.order_count !== undefined && ` · ${answer.order_count} order(s)`}
          {answer.contact_count !== undefined && ` · ${answer.contact_count} contact(s)`}
        </p>
        {answer.recent_orders && answer.recent_orders.length > 0 && (
          <ul className="report__list" aria-label={`Recent orders of ${answer.customer.id}`}>
            {answer.recent_orders.map((order) => (
              <li key={String(order.id)}>
                {order.id}: {describe(order, ['status', 'total', 'channel', 'created_at'])}
              </li>
            ))}
          </ul>
        )}
      </div>
    )
  }
  return <Raw call={call} />
}

function Raw({ call }: { call: McpToolCall }) {
  return (
    <div>
      <p className="muted">
        {call.tool}, recorded as {call.evidence_id}:
      </p>
      <pre className="code-block">{call.result}</pre>
    </div>
  )
}
