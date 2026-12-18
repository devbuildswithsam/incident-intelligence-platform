import { useEffect, useRef, useState } from 'react'

import { useLogFacets } from '../../hooks/useLogs'
import { LOG_LEVELS, type EntryFilters, type LogLevel } from '../../types/logs'
import { fromLocalInput, hasFilters, toLocalInput } from './logsView'

const SEARCH_DELAY_MS = 300
const EMPTY: EntryFilters = { levels: [] }

/**
 * Filters for the entry viewer: levels, service, host, time range and a
 * keyword. Services and hosts come from the incident's logs (the "facets").
 */
export function LogFilters(props: {
  incidentId: number
  filters: EntryFilters
  onChange: (filters: EntryFilters) => void
}) {
  const { filters, onChange } = props
  const facets = useLogFacets(props.incidentId)
  const change = (changes: Partial<EntryFilters>) => onChange({ ...filters, ...changes })
  // The newest filters, for the delayed keyword update (it runs after later renders).
  const latest = useRef(filters)
  useEffect(() => {
    latest.current = filters
  })

  // The keyword updates the URL only once typing pauses ("debouncing").
  const [keyword, setKeyword] = useState(filters.q ?? '')
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  useEffect(() => () => clearTimeout(timer.current), [])
  // Follow the URL when it changes from elsewhere (an evidence link clears the
  // filters). React's pattern for this: compare with the last value seen and
  // update the state during render, instead of in an effect.
  const [seenQ, setSeenQ] = useState(filters.q)
  if (filters.q !== seenQ) {
    setSeenQ(filters.q)
    if ((filters.q ?? '') !== keyword.trim()) setKeyword(filters.q ?? '')
  }

  const onKeyword = (value: string) => {
    setKeyword(value)
    clearTimeout(timer.current)
    timer.current = setTimeout(
      () => onChange({ ...latest.current, q: value.trim() || undefined }),
      SEARCH_DELAY_MS,
    )
  }

  const toggleLevel = (level: LogLevel) => {
    const levels = filters.levels.includes(level)
      ? filters.levels.filter((l) => l !== level)
      : LOG_LEVELS.filter((l) => l === level || filters.levels.includes(l))
    change({ levels })
  }

  const clear = () => {
    clearTimeout(timer.current)
    setKeyword('')
    onChange(EMPTY)
  }

  return (
    <form
      className="filters log-filters"
      role="search"
      aria-label="Filter log entries"
      onSubmit={(event) => event.preventDefault()}
    >
      <fieldset className="log-filters__levels">
        <legend>Level</legend>
        {LOG_LEVELS.map((level) => (
          <label key={level} className="checkbox">
            <input
              type="checkbox"
              checked={filters.levels.includes(level)}
              onChange={() => toggleLevel(level)}
            />
            {level}
          </label>
        ))}
      </fieldset>

      <label>
        Service
        <select
          value={filters.service ?? ''}
          onChange={(event) => change({ service: event.target.value || undefined })}
        >
          <option value="">All</option>
          {withCurrent(facets.data?.services, filters.service).map((service) => (
            <option key={service}>{service}</option>
          ))}
        </select>
      </label>

      <label>
        Host
        <select
          value={filters.host ?? ''}
          onChange={(event) => change({ host: event.target.value || undefined })}
        >
          <option value="">All</option>
          {withCurrent(facets.data?.hosts, filters.host).map((host) => (
            <option key={host}>{host}</option>
          ))}
        </select>
      </label>

      <label>
        From
        <input
          type="datetime-local"
          value={toLocalInput(filters.from)}
          onChange={(event) => change({ from: fromLocalInput(event.target.value) })}
        />
      </label>

      <label>
        To
        <input
          type="datetime-local"
          value={toLocalInput(filters.to)}
          // The input has whole minutes: "to 10:30" means up to 10:30:59.999.
          onChange={(event) => change({ to: endOfMinute(fromLocalInput(event.target.value)) })}
        />
      </label>

      <label className="filters__search">
        Keyword
        <input
          type="search"
          value={keyword}
          onChange={(event) => onKeyword(event.target.value)}
          placeholder="Message or stack trace"
        />
      </label>

      {hasFilters(filters) && (
        <button type="button" className="button--secondary" onClick={clear}>
          Clear filters
        </button>
      )}
    </form>
  )
}

/** The options, plus the current value if it's missing (e.g. from a shared link). */
function withCurrent(options: string[] | undefined, current: string | undefined): string[] {
  const list = options ?? []
  return current && !list.includes(current) ? [current, ...list] : list
}

function endOfMinute(iso: string | undefined): string | undefined {
  return iso ? new Date(new Date(iso).getTime() + 59_999).toISOString() : undefined
}
