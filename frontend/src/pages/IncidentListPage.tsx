import { Can } from '../auth/Can'
import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router'

import { PriorityBadge, StatusBadge } from '../components/IncidentBadges'
import { useIncidents } from '../hooks/useIncidents'
import { formatTime } from '../utils/format'
import {
  CATEGORIES,
  ENVIRONMENTS,
  PRIORITIES,
  STATUSES,
  type Incident,
  type IncidentListParams,
  type IncidentSort,
} from '../types/incident'

const PAGE_SIZE = 20
const SEARCH_DELAY_MS = 300

const SORT_OPTIONS: { value: IncidentSort; label: string }[] = [
  { value: '-created_at', label: 'Newest first' },
  { value: 'created_at', label: 'Oldest first' },
  { value: '-updated_at', label: 'Recently updated' },
  { value: 'priority', label: 'Priority (P1 first)' },
  { value: 'title', label: 'Title (A–Z)' },
]

const FILTERS = ['status', 'priority', 'category', 'environment'] as const
type FilterName = (typeof FILTERS)[number]

const FILTER_OPTIONS: Record<FilterName, readonly string[]> = {
  status: STATUSES,
  priority: PRIORITIES,
  category: CATEGORIES,
  environment: ENVIRONMENTS,
}

const FILTER_LABELS: Record<FilterName, string> = {
  status: 'Status',
  priority: 'Priority',
  category: 'Category',
  environment: 'Environment',
}

/** A URL value only if it's one of the allowed ones; anything else is ignored. */
function pick<T extends string>(value: string | null, allowed: readonly T[]): T | undefined {
  return allowed.find((option) => option === value)
}

/**
 * Read the list's state from the URL (?q=...&status=...&page=2). The URL is the
 * single source of truth, so the back button, reloading and shared links all
 * show the same view.
 */
function paramsFromUrl(search: URLSearchParams): IncidentListParams {
  const page = Number(search.get('page'))
  return {
    q: search.get('q')?.trim() || undefined,
    status: pick(search.get('status'), STATUSES),
    priority: pick(search.get('priority'), PRIORITIES),
    category: pick(search.get('category'), CATEGORIES),
    environment: pick(search.get('environment'), ENVIRONMENTS),
    page: Number.isInteger(page) && page > 1 ? page : 1,
    pageSize: PAGE_SIZE,
    sort: pick(
      search.get('sort'),
      SORT_OPTIONS.map((option) => option.value),
    ),
  }
}

export function IncidentListPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const params = paramsFromUrl(searchParams)
  const query = useIncidents(params)

  // Change one URL value. Any filter change goes back to page 1.
  const updateUrl = (changes: Record<string, string | undefined>) => {
    setSearchParams((current) => {
      const next = new URLSearchParams(current)
      for (const [key, value] of Object.entries(changes)) {
        if (value) next.set(key, value)
        else next.delete(key)
      }
      if (!('page' in changes)) next.delete('page')
      return next
    })
  }

  // The search box updates the URL only after typing pauses, so we don't
  // send a request for every key press ("debouncing").
  const [searchText, setSearchText] = useState(params.q ?? '')
  const searchTimer = useRef<ReturnType<typeof setTimeout>>(undefined)
  useEffect(() => () => clearTimeout(searchTimer.current), [])

  const onSearchChange = (value: string) => {
    setSearchText(value)
    clearTimeout(searchTimer.current)
    searchTimer.current = setTimeout(() => updateUrl({ q: value.trim() }), SEARCH_DELAY_MS)
  }

  const hasFilters = Boolean(params.q || FILTERS.some((name) => params[name]))
  const clearFilters = () => {
    clearTimeout(searchTimer.current)
    setSearchText('')
    setSearchParams({})
  }

  return (
    <section>
      <div className="page-header">
        <h1>Incidents</h1>
        <Can permission="incident:write">
          <Link to="/incidents/new" className="button-link">
            New incident
          </Link>
        </Can>
      </div>

      <form className="filters" role="search" onSubmit={(event) => event.preventDefault()}>
        <label className="filters__search">
          Search
          <input
            type="search"
            value={searchText}
            onChange={(event) => onSearchChange(event.target.value)}
            placeholder="Title, description or INC- code"
          />
        </label>

        {FILTERS.map((name) => (
          <label key={name}>
            {FILTER_LABELS[name]}
            <select
              value={params[name] ?? ''}
              onChange={(event) => updateUrl({ [name]: event.target.value })}
            >
              <option value="">All</option>
              {FILTER_OPTIONS[name].map((option) => (
                <option key={option} value={option}>
                  {option}
                </option>
              ))}
            </select>
          </label>
        ))}

        <label>
          Sort
          <select
            value={params.sort ?? '-created_at'}
            onChange={(event) => updateUrl({ sort: event.target.value })}
          >
            {SORT_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>

        {hasFilters && (
          <button type="button" className="button--secondary" onClick={clearFilters}>
            Clear filters
          </button>
        )}
      </form>

      {query.isPending && <p role="status">Loading incidents…</p>}

      {query.isError && (
        <div role="alert" className="panel panel--error">
          <strong>Could not load incidents.</strong>
          <p>{query.error.message}</p>
          <button type="button" onClick={() => void query.refetch()}>
            Retry
          </button>
        </div>
      )}

      {query.isSuccess && query.data.total === 0 && (
        <div className="empty">
          {hasFilters ? (
            <>
              <p>No incidents match these filters.</p>
              <button type="button" className="button--secondary" onClick={clearFilters}>
                Clear filters
              </button>
            </>
          ) : (
            <p>
              No incidents yet. Load the sample data with <code>python -m app.scripts.seed</code>.
            </p>
          )}
        </div>
      )}

      {query.isSuccess && query.data.total > 0 && (
        <>
          {/* aria-busy: while the next page loads, the old rows stay visible. */}
          <div className="table-wrap" aria-busy={query.isPlaceholderData}>
            <IncidentTable incidents={query.data.items} />
          </div>
          <Pagination
            page={query.data.page}
            pageSize={query.data.page_size}
            total={query.data.total}
            onPageChange={(page) => updateUrl({ page: String(page) })}
          />
        </>
      )}
    </section>
  )
}

function IncidentTable({ incidents }: { incidents: Incident[] }) {
  return (
    <table className="table">
      <thead>
        <tr>
          <th scope="col">Code</th>
          <th scope="col">Title</th>
          <th scope="col">Priority</th>
          <th scope="col">Status</th>
          <th scope="col">Category</th>
          <th scope="col">Environment</th>
          <th scope="col">Affected system</th>
          <th scope="col">Detected</th>
        </tr>
      </thead>
      <tbody>
        {incidents.map((incident) => (
          <tr key={incident.id}>
            <td className="nowrap">
              <Link to={`/incidents/${incident.id}`}>{incident.external_ref}</Link>
            </td>
            <td>
              <Link to={`/incidents/${incident.id}`}>{incident.title}</Link>
            </td>
            <td>
              <PriorityBadge priority={incident.priority} />
            </td>
            <td>
              <StatusBadge status={incident.status} />
            </td>
            <td>{incident.category}</td>
            <td>{incident.environment}</td>
            <td>{incident.affected_system}</td>
            <td className="nowrap muted">
              {formatTime(incident.detected_at ?? incident.created_at)}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function Pagination(props: {
  page: number
  pageSize: number
  total: number
  onPageChange: (page: number) => void
}) {
  const { page, pageSize, total, onPageChange } = props
  const first = (page - 1) * pageSize + 1
  const last = Math.min(page * pageSize, total)
  return (
    <nav className="pagination" aria-label="Pages">
      <span className="muted">
        {first <= total ? `Showing ${first}–${last} of ${total}` : `Page ${page} is empty`}
      </span>
      <button
        type="button"
        className="button--secondary"
        disabled={page <= 1}
        onClick={() => onPageChange(page - 1)}
      >
        Previous
      </button>
      <button
        type="button"
        className="button--secondary"
        disabled={last >= total}
        onClick={() => onPageChange(page + 1)}
      >
        Next
      </button>
    </nav>
  )
}
