import type { GuardrailEntry } from '../types/guardrails'

const SOURCES: Record<string, string> = {
  logs: 'the logs',
  knowledge: 'a knowledge passage',
  tool_results: 'a tool result',
  report: 'the report',
  answer: 'the answer',
}

/**
 * IIAPP-8: what the guardrails did, and why. Instructions hidden in the
 * evidence were removed before the AI read it; unredacted data in its answer
 * was redacted. Shown as plain text, like everything the AI or the evidence says.
 */
export function GuardrailNotice({ entries }: { entries: GuardrailEntry[] }) {
  if (entries.length === 0) return null
  return (
    <details className="panel guardrails" aria-label="Guardrails">
      <summary>
        🛡 Guardrails acted {entries.length} time{entries.length === 1 ? '' : 's'}
      </summary>
      <ul className="report__list">
        {entries.map((entry, index) => (
          <li key={index}>
            {entry.action === 'neutralised' ? 'Removed from ' : 'Redacted in '}
            {SOURCES[entry.source] ?? entry.source}: {entry.reason}
            {entry.excerpt && (
              <>
                {' '}
                <q className="muted">{entry.excerpt}</q>
              </>
            )}
          </li>
        ))}
      </ul>
    </details>
  )
}
