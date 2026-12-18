// TypeScript types matching the backend schemas (backend/app/schemas/incident.py).
// If the API changes, change these too. TypeScript then shows every place
// in the UI that needs updating.

export const PRIORITIES = ['P1', 'P2', 'P3', 'P4'] as const
export const STATUSES = ['New', 'In Progress', 'On Hold', 'Resolved', 'Closed'] as const
export const CATEGORIES = ['application', 'infrastructure', 'database', 'network', 'other'] as const
export const ENVIRONMENTS = ['production', 'staging', 'test', 'development'] as const

// "typeof PRIORITIES[number]" = the union 'P1' | 'P2' | 'P3' | 'P4'. Keeping the
// list and the type in one place means they can't drift apart.
export type Priority = (typeof PRIORITIES)[number]
export type Status = (typeof STATUSES)[number]
export type Category = (typeof CATEGORIES)[number]
export type Environment = (typeof ENVIRONMENTS)[number]

/** Mirrors IncidentRead. Times are ISO 8601 strings (e.g. "2026-11-28T10:02:00Z"). */
export interface Incident {
  id: number
  external_ref: string
  title: string
  description: string
  priority: Priority
  status: Status
  category: Category
  affected_system: string
  environment: Environment
  started_at: string | null
  detected_at: string | null
  resolved_at: string | null
  /** OPS-80: the alert that opened the incident (null when a person did). */
  trigger_source?: string | null
  trigger_key?: string | null
  trigger_state?: string | null
  trigger_seen_at?: string | null
  created_at: string
  updated_at: string
}

/** Mirrors IncidentListResponse. */
export interface IncidentPage {
  items: Incident[]
  total: number
  page: number
  page_size: number
}

/** The sort values the API accepts (IncidentSort). "-" means descending. */
export type IncidentSort =
  '-created_at' | 'created_at' | '-updated_at' | 'priority' | '-priority' | 'title'

/** Query parameters of GET /api/incidents. Empty filters are left out. */
export interface IncidentListParams {
  q?: string
  status?: Status
  priority?: Priority
  category?: Category
  environment?: Environment
  page?: number
  pageSize?: number
  sort?: IncidentSort
}

/** Mirrors IncidentCreate: what the "New incident" form sends. */
export interface IncidentCreate {
  title: string
  description: string
  priority: Priority
  category: Category
  affected_system: string
  environment: Environment
  started_at: string | null
  detected_at: string | null
}

/** Mirrors IncidentUpdate: every field optional, only changed ones are sent. */
export type IncidentUpdate = Partial<
  IncidentCreate & { status: Status; resolved_at: string | null }
>

/** Mirrors AuditEventRead (backend/app/schemas/audit.py). */
export interface AuditEvent {
  id: number
  occurred_at: string
  actor: string
  action: string
  entity_type: string
  entity_id: string
  before: Record<string, unknown> | null
  after: Record<string, unknown> | null
  note: string | null
}
