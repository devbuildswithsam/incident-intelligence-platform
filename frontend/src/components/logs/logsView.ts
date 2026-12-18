// The log viewer's state lives in the URL (?tab=logs&file=3&level=ERROR&page=2),
// like the incident list's filters. Reloading, the back button and shared
// links all show the same view. An evidence link adds ev=EV-LOG-<file>:<line>.

import { LOG_LEVELS, type EntryFilters, type LogLevel } from '../../types/logs'
import { parseLogEvidenceId, type LogLineRef } from '../../utils/evidence'

export const PAGE_SIZE = 100

/** URL keys that belong to the log viewer (cleared when an evidence link opens). */
export const VIEW_KEYS = ['file', 'ev', 'level', 'service', 'host', 'q', 'from', 'to', 'page']

export interface LogsView {
  /** The file shown: from `ev` if there is one, otherwise from `file`. */
  fileId: number | null
  /** The evidence line to jump to and highlight, if any. */
  target: LogLineRef | null
  evidenceId: string | null
  filters: EntryFilters
  page: number
}

function positiveInt(value: string | null): number | null {
  const number = Number(value)
  return value && Number.isInteger(number) && number > 0 ? number : null
}

/** A valid time as an ISO string, or undefined (bad values are ignored). */
function isoTime(value: string | null): string | undefined {
  if (!value) return undefined
  return Number.isNaN(new Date(value).getTime()) ? undefined : value
}

export function viewFromUrl(search: URLSearchParams): LogsView {
  const evidenceId = search.get('ev')
  const target = parseLogEvidenceId(evidenceId)
  const levels = (search.get('level') ?? '')
    .split(',')
    .filter((level): level is LogLevel => (LOG_LEVELS as readonly string[]).includes(level))
  return {
    fileId: target?.fileId ?? positiveInt(search.get('file')),
    target,
    evidenceId: target ? evidenceId : null,
    filters: {
      levels,
      service: search.get('service') || undefined,
      host: search.get('host') || undefined,
      q: search.get('q')?.trim() || undefined,
      from: isoTime(search.get('from')),
      to: isoTime(search.get('to')),
    },
    page: positiveInt(search.get('page')) ?? 1,
  }
}

/** The URL values for a set of filters (undefined = remove the key). */
export function filtersToUrl(filters: EntryFilters): Record<string, string | undefined> {
  return {
    level: filters.levels.length ? filters.levels.join(',') : undefined,
    service: filters.service,
    host: filters.host,
    q: filters.q,
    from: filters.from,
    to: filters.to,
  }
}

export function hasFilters(filters: EntryFilters): boolean {
  return Boolean(
    filters.levels.length ||
    filters.service ||
    filters.host ||
    filters.q ||
    filters.from ||
    filters.to,
  )
}

// <input type="datetime-local"> works in the user's local time, without a
// time zone ("2026-03-14T10:30"). The URL and the API use UTC ISO strings.

/** ISO (UTC) -> "YYYY-MM-DDTHH:mm" in local time, for the input's value. */
export function toLocalInput(iso: string | undefined): string {
  if (!iso) return ''
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  const pad = (n: number) => String(n).padStart(2, '0')
  return (
    `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}` +
    `T${pad(date.getHours())}:${pad(date.getMinutes())}`
  )
}

/** The input's local value -> ISO (UTC), or undefined if empty or invalid. */
export function fromLocalInput(value: string): string | undefined {
  if (!value) return undefined
  const date = new Date(value) // no zone in the text: read as local time
  return Number.isNaN(date.getTime()) ? undefined : date.toISOString()
}
