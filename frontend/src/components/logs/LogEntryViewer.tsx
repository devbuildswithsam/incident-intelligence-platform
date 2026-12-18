import { useEffect, useRef, type Ref } from 'react'
import { Link } from 'react-router'

import { useLogEntries } from '../../hooks/useLogs'
import type { EntryFilters, EntryQuery, LogEntry, LogFile } from '../../types/logs'
import { formatTime } from '../../utils/format'
import { LogFilters } from './LogFilters'
import { PAGE_SIZE, hasFilters, type LogsView } from './logsView'

/**
 * One file's parsed entries, page by page, with filters. With an evidence
 * target (ev=EV-LOG-<file>:<line> in the URL) it opens the page with that line,
 * scrolls to it and highlights it.
 */
export function LogEntryViewer(props: {
  incidentId: number
  file: LogFile
  view: LogsView
  onFiltersChange: (filters: EntryFilters) => void
  onPageChange: (page: number) => void
}) {
  const { view } = props
  const query: EntryQuery = {
    ...view.filters,
    limit: PAGE_SIZE,
    offset: (view.page - 1) * PAGE_SIZE,
    atLine: view.target?.lineNo,
  }
  const entries = useLogEntries(props.incidentId, props.file.id, query)
  const highlighted = view.target ? (entries.data?.target_line_no ?? null) : null

  // Scroll the highlighted row into view once it's on screen.
  const targetRow = useRef<HTMLTableRowElement>(null)
  useEffect(() => {
    if (highlighted !== null && !entries.isPlaceholderData) {
      targetRow.current?.scrollIntoView?.({ block: 'center' })
    }
  }, [highlighted, entries.isPlaceholderData, view.evidenceId])

  return (
    <section aria-labelledby="entries-heading">
      <h2 id="entries-heading">
        Entries <span className="muted">· {props.file.original_name}</span>
      </h2>
      <LogFilters
        incidentId={props.incidentId}
        filters={view.filters}
        onChange={props.onFiltersChange}
      />

      {entries.isPending && <p role="status">Loading entries…</p>}
      {entries.isError && (
        <div role="alert" className="panel panel--error">
          <strong>Could not load the entries.</strong>
          <p>{entries.error.message}</p>
          <button type="button" onClick={() => void entries.refetch()}>
            Retry
          </button>
        </div>
      )}

      {entries.isSuccess && (
        <>
          {view.target && entries.data.target_line_no === null && !entries.isPlaceholderData && (
            <p role="alert" className="panel panel--error">
              Line {view.target.lineNo} of {props.file.original_name} was not found.
            </p>
          )}
          {entries.data.total === 0 ? (
            <div className="empty">
              <p>
                {hasFilters(view.filters)
                  ? 'No entries match these filters.'
                  : 'This file has no entries.'}
              </p>
            </div>
          ) : (
            <>
              <div className="table-wrap" aria-busy={entries.isPlaceholderData}>
                <table className="table log-table" aria-label="Log entries">
                  <thead>
                    <tr>
                      <th scope="col">Line</th>
                      <th scope="col">Time</th>
                      <th scope="col">Level</th>
                      <th scope="col">Service</th>
                      <th scope="col">Host</th>
                      <th scope="col">Message</th>
                    </tr>
                  </thead>
                  <tbody>
                    {entries.data.items.map((entry) => (
                      <EntryRow
                        key={entry.id}
                        entry={entry}
                        highlighted={entry.line_no === highlighted}
                        rowRef={entry.line_no === highlighted ? targetRow : undefined}
                      />
                    ))}
                  </tbody>
                </table>
              </div>
              <EntryPagination
                offset={entries.data.offset}
                limit={entries.data.limit}
                shown={entries.data.items.length}
                total={entries.data.total}
                onPageChange={props.onPageChange}
              />
            </>
          )}
        </>
      )}
    </section>
  )
}

function EntryRow(props: {
  entry: LogEntry
  highlighted: boolean
  rowRef?: Ref<HTMLTableRowElement>
}) {
  const { entry } = props
  const lines =
    entry.end_line_no > entry.line_no ? `${entry.line_no}–${entry.end_line_no}` : entry.line_no
  return (
    <tr
      ref={props.rowRef}
      id={`line-${entry.line_no}`}
      className={props.highlighted ? 'row--target' : undefined}
      aria-current={props.highlighted ? 'true' : undefined}
    >
      <td className="nowrap log-table__line">
        {/* A link to this exact line, shareable like the evidence links in reports. */}
        <Link
          to={{ search: `?tab=logs&ev=${encodeURIComponent(entry.evidence_id)}` }}
          title={entry.evidence_id}
        >
          {lines}
        </Link>
      </td>
      <td className="nowrap muted">{formatSeconds(entry.timestamp)}</td>
      <td>{entry.level && <LevelBadge level={entry.level} />}</td>
      <td className="nowrap">{entry.service ?? '—'}</td>
      <td className="nowrap">{entry.host ?? '—'}</td>
      <td className="log-table__message">
        <span className="mono">{entry.message}</span>
        {entry.stack_trace && (
          <details>
            <summary>Stack trace</summary>
            <pre className="mono">{entry.stack_trace}</pre>
          </details>
        )}
      </td>
    </tr>
  )
}

export function LevelBadge({ level }: { level: string }) {
  return <span className={`badge level level--${level.toLowerCase()}`}>{level}</span>
}

const secondsFormat = new Intl.DateTimeFormat(undefined, {
  dateStyle: 'short',
  timeStyle: 'medium',
})

/** Log times need seconds; the shared formatTime() stops at minutes. */
function formatSeconds(value: string | null): string {
  return value ? secondsFormat.format(new Date(value)) : formatTime(null)
}

function EntryPagination(props: {
  offset: number
  limit: number
  shown: number
  total: number
  onPageChange: (page: number) => void
}) {
  const page = Math.floor(props.offset / props.limit) + 1
  const pages = Math.max(1, Math.ceil(props.total / props.limit))
  return (
    <nav className="pagination" aria-label="Entry pages">
      <span className="muted">
        Entries {props.offset + 1}–{props.offset + props.shown} of {props.total.toLocaleString()} ·
        page {page} of {pages}
      </span>
      <button
        type="button"
        className="button--secondary"
        disabled={page <= 1}
        onClick={() => props.onPageChange(page - 1)}
      >
        Previous
      </button>
      <button
        type="button"
        className="button--secondary"
        disabled={page >= pages}
        onClick={() => props.onPageChange(page + 1)}
      >
        Next
      </button>
    </nav>
  )
}
