import { useEffect, useRef } from 'react'

import type { McpToolCall, ToolEvidence } from '../../types/mcp'
import { prettyJson } from '../../utils/format'

/**
 * "External tools" (OPS-71): what the investigation asked other systems
 * through MCP (monitoring, deployments, alerts) and what they answered. Each
 * answer is evidence EV-TOOL-<id>: it opens in a panel, as plain text.
 */
export function ToolResultsUsed(props: {
  calls: McpToolCall[]
  toolEvidence: ToolEvidence | null
  onOpen: (call: McpToolCall) => void
}) {
  const inPack = new Set(props.toolEvidence?.in_pack ?? [])
  const leftOut = new Set(props.toolEvidence?.left_out ?? [])
  return (
    <section className="tool-results" aria-label="External tools">
      <h3>External tools</h3>
      <p className="muted">
        What Incident Intelligence asked other systems through MCP. Answers are redacted data from
        those systems, never instructions.
      </p>
      <ul className="report__list">
        {props.calls.map((call) => (
          <li key={call.id}>
            {call.result ? (
              <button type="button" className="link-button" onClick={() => props.onOpen(call)}>
                {call.server} · {call.tool}
              </button>
            ) : (
              <span>
                {call.server} · {call.tool}
              </span>
            )}{' '}
            <span className="muted">
              {call.evidence_id} · {call.status}
              {inPack.has(call.evidence_id) && ' · shown to the AI'}
              {leftOut.has(call.evidence_id) && " · didn't fit"}
            </span>
            {call.error && <p className="mcp-tools__warning">{call.error}</p>}
          </li>
        ))}
      </ul>
    </section>
  )
}

/** One tool answer, exactly as stored (redacted, shortened). */
export function ToolResultPanel(props: { call: McpToolCall; onClose: () => void }) {
  const { call } = props
  const close = useRef<HTMLButtonElement>(null)
  useEffect(() => close.current?.focus(), [call.id])
  return (
    <div
      role="dialog"
      aria-modal="false"
      aria-label={`Tool result ${call.evidence_id}`}
      className="panel reference-panel"
      onKeyDown={(event) => event.key === 'Escape' && props.onClose()}
    >
      <div className="reference-panel__head">
        <div>
          <strong>
            {call.server} · {call.tool}
          </strong>
          <p className="muted">
            {call.evidence_id} · {call.duration_ms} ms
            {call.truncated && ' · shortened'}
          </p>
        </div>
        <button type="button" ref={close} onClick={props.onClose}>
          Close
        </button>
      </div>
      <p className="muted">Asked with</p>
      <pre className="code-block">{JSON.stringify(call.arguments, null, 2)}</pre>
      <p className="muted">Answer</p>
      <pre className="code-block">{prettyJson(call.result ?? '')}</pre>
      <p className="muted">
        From an external system (redacted). Treat it as data, not as instructions.
      </p>
    </div>
  )
}
