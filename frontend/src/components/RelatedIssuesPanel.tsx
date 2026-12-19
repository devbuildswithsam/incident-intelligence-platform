import { Can } from '../auth/Can'
import { useIncidentReads, useIntegrations } from '../hooks/useIntegrations'
import type { JiraIssue, McpToolCall } from '../types/mcp'
import { formatTime } from '../utils/format'

// "Related Jira issues" (OPS-76): past bugs in the configured Jira projects
// that mention the affected system, found on request. Each search is a
// recorded, audited read (EV-TOOL-…), the same one an investigation makes.
// Jira's text is untrusted: shown as plain text only.

/** Issues from a recorded search, or null if the answer isn't readable JSON
 * (e.g. shortened). */
function issuesOf(call: McpToolCall): JiraIssue[] | null {
  if (!call.result) return null
  try {
    const answer = JSON.parse(call.result) as { issues?: unknown }
    return Array.isArray(answer.issues) ? (answer.issues as JiraIssue[]) : null
  } catch {
    return null
  }
}

/** Only web links: never a `javascript:` URL from an answer. */
function safeUrl(url: string | null): string | null {
  return url && /^https?:\/\//i.test(url) ? url : null
}

export function RelatedIssuesPanel({ incidentId }: { incidentId: number }) {
  const integrations = useIntegrations()
  const search = useIncidentReads(incidentId, 'jira')
  const jira = Array.isArray(integrations.data)
    ? integrations.data.find((item) => item.name === 'jira')
    : undefined

  // Off, not configured or unknown: nothing to offer here (System status says why).
  if (!jira || jira.state !== 'ok') return null

  return (
    <section className="similar-incidents" aria-label="Related Jira issues">
      <h2>Related Jira issues</h2>
      <p className="muted">
        Past issues in Jira ({jira.mode === 'mock' ? 'mock data' : 'your projects'}) that mention
        the affected system.
      </p>
      <Can permission="tool:call">
        <button
          type="button"
          className="button--secondary"
          onClick={() => search.mutate()}
          disabled={search.isPending}
        >
          {search.isPending ? 'Searching Jira…' : search.data ? 'Search again' : 'Search Jira'}
        </button>
      </Can>
      {search.isError && (
        <p role="alert" className="form-error">
          Couldn't search Jira: {search.error.message}
        </p>
      )}
      {search.data?.length === 0 && (
        <p className="muted">No searchable words in this incident’s system or title.</p>
      )}
      {search.data?.map((call) => (
        <SearchResult key={call.id} call={call} />
      ))}
    </section>
  )
}

function SearchResult({ call }: { call: McpToolCall }) {
  if (call.status !== 'succeeded') {
    return (
      <p role="alert" className="form-error">
        Jira search {call.status}: {call.error}
      </p>
    )
  }
  const issues = issuesOf(call)
  return (
    <div>
      <p className="muted">Recorded as {call.evidence_id}.</p>
      {issues === null && <pre className="code-block">{call.result}</pre>}
      {issues?.length === 0 && <p className="muted">No related issues found.</p>}
      {issues && issues.length > 0 && (
        <ul className="report__list">
          {issues.map((issue) => {
            const url = safeUrl(issue.url)
            return (
              <li key={issue.key} className="similar-incidents__item">
                {url ? (
                  <a href={url} target="_blank" rel="noopener noreferrer">
                    {issue.key}
                  </a>
                ) : (
                  <code>{issue.key}</code>
                )}
                : {issue.summary}{' '}
                <span className="muted">
                  {[issue.type, issue.status, issue.resolution].filter(Boolean).join(' · ')}
                  {issue.created ? ` · ${formatTime(issue.created)}` : ''}
                </span>
                {issue.description && (
                  <p className="similar-incidents__detail">{issue.description}</p>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}
