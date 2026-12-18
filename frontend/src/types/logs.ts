// TypeScript types for log files, entries, error groups, timeline markers and
// the timeline. They mirror backend/app/schemas/log_file.py, log_entry.py,
// error_group.py, timeline_marker.py and evidence.py. Times are ISO 8601 strings.

export const LOG_LEVELS = ['DEBUG', 'INFO', 'WARN', 'ERROR', 'FATAL'] as const
export type LogLevel = (typeof LOG_LEVELS)[number]

/** File types the backend accepts (ALLOWED_TYPES in log_file_service.py). */
export const LOG_EXTENSIONS = ['.log', '.txt', '.json', '.jsonl'] as const

export type LogFileStatus = 'uploaded' | 'parsed' | 'failed'

/** Mirrors LogFileRead. */
export interface LogFile {
  id: number
  incident_id: number
  original_name: string
  size_bytes: number
  sha256: string
  content_type: string
  status: LogFileStatus
  format: string | null
  entry_count: number | null
  parse_error: string | null
  uploaded_at: string
}

/** Mirrors LogEntryRead. */
export interface LogEntry {
  id: number
  log_file_id: number
  evidence_id: string
  line_no: number
  end_line_no: number
  timestamp: string | null
  level: LogLevel | null
  service: string | null
  host: string | null
  logger: string | null
  message: string
  trace_id: string | null
  request_id: string | null
  transaction_id: string | null
  stack_trace: string | null
  attributes: Record<string, unknown>
}

/** Mirrors LogEntryPage. */
export interface LogEntryPage {
  items: LogEntry[]
  total: number
  offset: number
  limit: number
  target_line_no: number | null
}

/** Mirrors LogFacets. */
export interface LogFacets {
  services: string[]
  hosts: string[]
  first_timestamp: string | null
  last_timestamp: string | null
}

/** Filters for the entry viewer. Empty means "any". Times are ISO strings in UTC. */
export interface EntryFilters {
  levels: LogLevel[]
  service?: string
  host?: string
  q?: string
  from?: string
  to?: string
}

/** Where the viewer is: a page, or the page containing a line (atLine). */
export interface EntryQuery extends EntryFilters {
  limit: number
  offset: number
  atLine?: number
}

/** Mirrors ErrorGroupRead. */
export interface ErrorGroup {
  id: number
  incident_id: number
  evidence_id: string
  rank: number
  template: string
  service: string | null
  level: LogLevel | null
  count: number
  first_seen: string | null
  last_seen: string | null
  sample_entry_ids: number[]
  sample_evidence_ids: string[]
  last_entry_id: number | null
  count_before: number
  count_during: number
  is_spike: boolean
  computed_at: string
}

export type TimelineKind =
  | 'incident_started'
  | 'incident_detected'
  | 'marker'
  | 'change'
  | 'error_first_seen'
  | 'error_last_seen'
  | 'incident_resolved'

/** Mirrors TimelineEventRead. */
export interface TimelineEvent {
  time: string
  kind: TimelineKind
  title: string
  evidence_ids: string[]
}

export const MARKER_KINDS = ['deployment', 'config_change', 'other'] as const
export type MarkerKind = (typeof MARKER_KINDS)[number]

export const MARKER_KIND_LABELS: Record<MarkerKind, string> = {
  deployment: 'Deployment',
  config_change: 'Config change',
  other: 'Other',
}

/** Mirrors MarkerCreate. `time` is ISO with a time zone. */
export interface MarkerCreate {
  time: string
  kind: MarkerKind
  title: string
  details?: string | null
}

/** Mirrors MarkerRead. */
export interface TimelineMarker extends MarkerCreate {
  id: number
  incident_id: number
  evidence_id: string
  details: string | null
  created_by: string
  created_at: string
}
