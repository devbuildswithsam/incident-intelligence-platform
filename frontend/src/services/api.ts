// API client: the only place that knows how to talk to the backend.
// Components call these functions instead of using fetch() directly.
//
// URLs are relative (/api/...). In development the Vite proxy forwards them to
// the backend, so no backend address is hard-coded in browser code.

import type { Integration, McpServer, McpToolCall } from '../types/mcp'
import type { Comparison, RunDetail, RunSummary } from '../types/evaluation'
import type { ApiToken, ManagedUser, Me, NewApiToken, Permission, Role, User } from '../types/auth'
import type {
  AuditEvent,
  Incident,
  IncidentCreate,
  IncidentListParams,
  IncidentPage,
  IncidentUpdate,
} from '../types/incident'
import type {
  ActionType,
  Investigation,
  PendingAction,
  PromptFeedbackSummary,
  Rating,
  ReportFeedback,
  RootCause,
  RootCauseStatus,
  ValidatedResolution,
} from '../types/investigation'
import type {
  AskResponse,
  DocumentCategory,
  DocumentChunks,
  DocumentDetail,
  DocumentListItem,
  IndexStatus,
  Job,
  SearchResponse,
  SimilarIncidentsResponse,
} from '../types/knowledge'
import type {
  EntryQuery,
  ErrorGroup,
  LogEntryPage,
  LogFacets,
  LogFile,
  MarkerCreate,
  TimelineEvent,
  TimelineMarker,
} from '../types/logs'

/**
 * Sent with every request (OPS-85). With sign-in on, the backend refuses
 * writes without it: other websites can't add custom headers to requests they
 * make a browser send, so a forged form can't use the user's session cookie.
 */
export const CSRF_HEADERS = { 'X-Requested-With': 'Incident Intelligence' } as const

/** Mirrors HealthResponse in backend/app/api/health.py. */
export interface HealthResponse {
  status: 'ok' | 'degraded'
  version: string
  database: 'ok' | 'unavailable'
}

/** Raised when the backend answers with a non-2xx HTTP status. */
export class ApiError extends Error {
  readonly status: number
  /** For 422 responses: message per field, e.g. {"title": "String should have ..."}. */
  readonly fieldErrors: Record<string, string>

  constructor(status: number, message: string, fieldErrors: Record<string, string> = {}) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.fieldErrors = fieldErrors
  }
}

interface ValidationDetail {
  loc?: (string | number)[]
  msg?: string
}

/**
 * Turn an error response into an ApiError. The backend sends
 * {"detail": "Incident 9 not found"} (404) or
 * {"detail": [{"loc": ["body", "title"], "msg": "..."}]} (422).
 */
function errorFromBody(status: number, bodyText: string, path: string): ApiError {
  const fallback = `Request to ${path} failed with HTTP ${status}`
  try {
    const body: unknown = JSON.parse(bodyText)
    const detail = (body as { detail?: unknown }).detail
    if (typeof detail === 'string') return new ApiError(status, detail)
    if (Array.isArray(detail)) {
      const fieldErrors: Record<string, string> = {}
      for (const error of detail as ValidationDetail[]) {
        const field = error.loc?.[0] === 'body' ? error.loc[1] : undefined
        if (typeof field === 'string' && error.msg) fieldErrors[field] = error.msg
      }
      const message = (detail as ValidationDetail[]).map((e) => e.msg ?? 'Invalid value').join('; ')
      return new ApiError(status, message, fieldErrors)
    }
  } catch {
    // Not JSON (e.g. an HTML error page from a proxy): use the fallback.
  }
  return new ApiError(status, fallback)
}

async function toApiError(response: Response, path: string): Promise<ApiError> {
  let text = ''
  try {
    text = await response.text()
  } catch {
    // No readable body: errorFromBody uses the fallback message.
  }
  return errorFromBody(response.status, text, path)
}

// The access token lives 15 minutes (IIAPP-6). When the API answers 401, ask
// once for a new one with the refresh cookie and repeat the request. Calls
// made at the same moment share one refresh: a refresh token works only once.
let refreshing: Promise<boolean> | null = null

export function refreshSession(): Promise<boolean> {
  refreshing ??= fetch('/api/auth/refresh', { method: 'POST', headers: CSRF_HEADERS })
    .then((response) => response.ok)
    .catch(() => false)
    .finally(() => {
      refreshing = null
    })
  return refreshing
}

const NO_RETRY = ['/api/auth/login', '/api/auth/refresh', '/api/auth/logout']

async function send(path: string, init: RequestInit): Promise<Response> {
  const response = await fetch(path, init)
  if (response.status !== 401 || NO_RETRY.includes(path)) return response
  return (await refreshSession()) ? fetch(path, init) : response
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await send(path, {
    ...init,
    headers: { Accept: 'application/json', ...CSRF_HEADERS, ...init.headers },
  })
  if (!response.ok) throw await toApiError(response, path)
  return (await response.json()) as T
}

function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  return request<T>(path, { signal })
}

function sendJson<T>(method: 'POST' | 'PATCH' | 'PUT', path: string, body: unknown): Promise<T> {
  return request<T>(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export function fetchHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return getJson<HealthResponse>('/api/health', signal)
}

/** The external MCP servers in MCP_SERVERS, their tools and what Incident Intelligence allows (OPS-70). */
export function fetchMcpServers(signal?: AbortSignal): Promise<McpServer[]> {
  return getJson<McpServer[]>('/api/mcp/servers', signal)
}

/** Jira, Grafana and the CRM: mode and state (P7). */
export function fetchIntegrations(signal?: AbortSignal): Promise<Integration[]> {
  return getJson<Integration[]>('/api/integrations', signal)
}

/** Run the reads an integration plans for an incident, e.g. related Jira issues (OPS-76). */
export function runIncidentReads(incidentId: number, name: string): Promise<McpToolCall[]> {
  return sendJson<McpToolCall[]>('POST', `/api/incidents/${incidentId}/integrations/${name}`, {})
}

/** Build "?q=...&status=..." from the params, skipping empty values. */
export function incidentQueryString(params: IncidentListParams): string {
  const query = new URLSearchParams()
  if (params.q) query.set('q', params.q)
  if (params.status) query.set('status', params.status)
  if (params.priority) query.set('priority', params.priority)
  if (params.category) query.set('category', params.category)
  if (params.environment) query.set('environment', params.environment)
  if (params.page && params.page > 1) query.set('page', String(params.page))
  if (params.pageSize) query.set('page_size', String(params.pageSize))
  if (params.sort) query.set('sort', params.sort)
  const text = query.toString()
  return text ? `?${text}` : ''
}

export function fetchIncidents(
  params: IncidentListParams,
  signal?: AbortSignal,
): Promise<IncidentPage> {
  return getJson<IncidentPage>(`/api/incidents${incidentQueryString(params)}`, signal)
}

export function fetchIncident(id: number, signal?: AbortSignal): Promise<Incident> {
  return getJson<Incident>(`/api/incidents/${id}`, signal)
}

export function fetchIncidentAudit(id: number, signal?: AbortSignal): Promise<AuditEvent[]> {
  return getJson<AuditEvent[]>(`/api/incidents/${id}/audit`, signal)
}

export function createIncident(data: IncidentCreate): Promise<Incident> {
  return sendJson<Incident>('POST', '/api/incidents', data)
}

/** Send only the fields that change (PATCH = partial update). */
export function updateIncident(id: number, changes: IncidentUpdate): Promise<Incident> {
  return sendJson<Incident>('PATCH', `/api/incidents/${id}`, changes)
}

// --- Logs ----------------------------------------------------------------------------

export function fetchLogFiles(incidentId: number, signal?: AbortSignal): Promise<LogFile[]> {
  return getJson<LogFile[]>(`/api/incidents/${incidentId}/logs`, signal)
}

export function logFileDownloadUrl(incidentId: number, fileId: number): string {
  return `/api/incidents/${incidentId}/logs/${fileId}/download`
}

export function fetchLogFacets(incidentId: number, signal?: AbortSignal): Promise<LogFacets> {
  return getJson<LogFacets>(`/api/incidents/${incidentId}/logs/facets`, signal)
}

/** Build the entries query string, skipping empty values. Levels repeat: level=WARN&level=ERROR. */
export function entryQueryString(query: EntryQuery): string {
  const params = new URLSearchParams()
  for (const level of query.levels) params.append('level', level)
  if (query.service) params.set('service', query.service)
  if (query.host) params.set('host', query.host)
  if (query.q) params.set('q', query.q)
  if (query.from) params.set('from', query.from)
  if (query.to) params.set('to', query.to)
  params.set('limit', String(query.limit))
  params.set('offset', String(query.offset))
  if (query.atLine) params.set('at_line', String(query.atLine))
  return `?${params.toString()}`
}

export function fetchLogEntries(
  incidentId: number,
  fileId: number,
  query: EntryQuery,
  signal?: AbortSignal,
): Promise<LogEntryPage> {
  return getJson<LogEntryPage>(
    `/api/incidents/${incidentId}/logs/${fileId}/entries${entryQueryString(query)}`,
    signal,
  )
}

export function fetchErrorGroups(
  incidentId: number,
  limit: number,
  signal?: AbortSignal,
): Promise<ErrorGroup[]> {
  return getJson<ErrorGroup[]>(`/api/incidents/${incidentId}/error-groups?limit=${limit}`, signal)
}

export function fetchTimeline(incidentId: number, signal?: AbortSignal): Promise<TimelineEvent[]> {
  return getJson<TimelineEvent[]>(`/api/incidents/${incidentId}/timeline`, signal)
}

/**
 * Upload one log file. Uses XMLHttpRequest instead of fetch(), because only
 * XMLHttpRequest reports upload progress. `onProgress` gets 0..1.
 */
export function uploadLogFile(
  incidentId: number,
  file: File,
  onProgress?: (fraction: number) => void,
): Promise<LogFile> {
  const form = new FormData()
  form.append('file', file) // the backend reads the form field named "file"
  return uploadForm<LogFile>(`/api/incidents/${incidentId}/logs`, form, onProgress)
}

/** POST a multipart form with XMLHttpRequest, reporting upload progress (0..1). */
function uploadForm<T>(
  path: string,
  form: FormData,
  onProgress?: (fraction: number) => void,
): Promise<T> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', path)
    xhr.setRequestHeader('Accept', 'application/json')
    xhr.setRequestHeader('X-Requested-With', CSRF_HEADERS['X-Requested-With'])
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) onProgress(event.loaded / event.total)
    }
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText) as T)
        } catch {
          reject(new ApiError(xhr.status, 'The server sent an unreadable answer.'))
        }
      } else {
        reject(errorFromBody(xhr.status, xhr.responseText, path))
      }
    }
    xhr.onerror = () => reject(new ApiError(0, 'Upload failed: the server could not be reached.'))
    xhr.send(form)
  })
}

// --- Timeline markers ----------------------------------------------------------------

export function createMarker(incidentId: number, data: MarkerCreate): Promise<TimelineMarker> {
  return sendJson<TimelineMarker>('POST', `/api/incidents/${incidentId}/markers`, data)
}

/** DELETE answers 204 with no body, so this doesn't read JSON. */
export async function deleteMarker(incidentId: number, markerId: number): Promise<void> {
  const path = `/api/incidents/${incidentId}/markers/${markerId}`
  const response = await send(path, {
    method: 'DELETE',
    headers: { Accept: 'application/json', ...CSRF_HEADERS },
  })
  if (!response.ok) throw await toApiError(response, path)
}

// --- Investigations (P3) ------------------------------------------------------------

export function fetchInvestigations(
  incidentId: number,
  signal?: AbortSignal,
): Promise<Investigation[]> {
  return getJson<Investigation[]>(`/api/incidents/${incidentId}/investigations`, signal)
}

/** Starts the AI analysis in the background (202). Poll the list to follow it. */
export function startInvestigation(incidentId: number): Promise<Investigation> {
  return sendJson<Investigation>('POST', `/api/incidents/${incidentId}/investigations`, {})
}

/** Answer a waiting investigation's question; it continues from there (OPS-64). */
export function answerInvestigation(
  investigationId: number,
  option: string,
): Promise<Investigation> {
  return sendJson<Investigation>('POST', `/api/investigations/${investigationId}/answer`, {
    option,
  })
}

/** Queue a failed job again; it continues at the step that failed. */
export function retryJob(jobId: number): Promise<unknown> {
  return sendJson<unknown>('POST', `/api/jobs/${jobId}/retry`, {})
}

export function changeRootCauseStatus(
  rootCauseId: number,
  status: RootCauseStatus,
  note: string | null,
): Promise<RootCause> {
  return sendJson<RootCause>('PATCH', `/api/root-causes/${rootCauseId}/status`, { status, note })
}

// --- Pending actions (nothing is sent without approval) ------------------------------------

export function fetchActions(incidentId: number, signal?: AbortSignal): Promise<PendingAction[]> {
  return getJson<PendingAction[]>(`/api/incidents/${incidentId}/actions`, signal)
}

export function draftActions(investigationId: number): Promise<PendingAction[]> {
  return sendJson<PendingAction[]>(
    'POST',
    `/api/investigations/${investigationId}/draft-actions`,
    {},
  )
}

/** An engineer drafts an action by hand (OPS-72: an external tool call). It still needs approval. */
export function createAction(
  incidentId: number,
  type: ActionType,
  payload: Record<string, unknown>,
): Promise<PendingAction> {
  return sendJson<PendingAction>('POST', `/api/incidents/${incidentId}/actions`, { type, payload })
}

export function editAction(
  actionId: number,
  payload: Record<string, unknown>,
): Promise<PendingAction> {
  return sendJson<PendingAction>('PATCH', `/api/actions/${actionId}`, { payload })
}

export function approveAction(actionId: number): Promise<PendingAction> {
  return sendJson<PendingAction>('POST', `/api/actions/${actionId}/approve`, {})
}

export function rejectAction(actionId: number, note: string | null): Promise<PendingAction> {
  return sendJson<PendingAction>('POST', `/api/actions/${actionId}/reject`, { note })
}

export function executeAction(actionId: number): Promise<PendingAction> {
  return sendJson<PendingAction>('POST', `/api/actions/${actionId}/execute`, {})
}

// --- Feedback and validated resolutions (OPS-33) --------------------------------------

export function fetchReportFeedback(
  reportId: number,
  signal?: AbortSignal,
): Promise<ReportFeedback[]> {
  return getJson<ReportFeedback[]>(`/api/rca-reports/${reportId}/feedback`, signal)
}

export function sendReportFeedback(
  reportId: number,
  rating: Rating,
  comment: string | null,
): Promise<ReportFeedback> {
  return sendJson<ReportFeedback>('POST', `/api/rca-reports/${reportId}/feedback`, {
    rating,
    comment,
  })
}

export function fetchFeedbackSummary(signal?: AbortSignal): Promise<PromptFeedbackSummary[]> {
  return getJson<PromptFeedbackSummary[]>('/api/feedback/summary', signal)
}

export function fetchRootCauses(incidentId: number, signal?: AbortSignal): Promise<RootCause[]> {
  return getJson<RootCause[]>(`/api/incidents/${incidentId}/root-causes`, signal)
}

/** null when the incident has no validated resolution yet. */
export function fetchResolution(
  incidentId: number,
  signal?: AbortSignal,
): Promise<ValidatedResolution | null> {
  return getJson<ValidatedResolution | null>(`/api/incidents/${incidentId}/resolution`, signal)
}

export function saveResolution(
  incidentId: number,
  data: { text: string; root_cause_id: number | null },
): Promise<ValidatedResolution> {
  return sendJson<ValidatedResolution>('PUT', `/api/incidents/${incidentId}/resolution`, data)
}

// --- Knowledge base (OPS-44) -----------------------------------------------------------

/** Upload a document (PDF, TXT or Markdown). Ingestion then runs in the background. */
export function uploadDocument(
  data: { file: File; title: string | null; category: DocumentCategory },
  onProgress?: (fraction: number) => void,
): Promise<DocumentDetail> {
  const form = new FormData()
  form.append('file', data.file)
  if (data.title) form.append('title', data.title)
  form.append('category', data.category)
  return uploadForm<DocumentDetail>('/api/documents', form, onProgress)
}

export function fetchDocuments(signal?: AbortSignal): Promise<DocumentListItem[]> {
  return getJson<DocumentListItem[]>('/api/documents?limit=200', signal)
}

export function fetchDocument(id: number, signal?: AbortSignal): Promise<DocumentDetail> {
  return getJson<DocumentDetail>(`/api/documents/${id}`, signal)
}

export function fetchDocumentChunks(id: number, signal?: AbortSignal): Promise<DocumentChunks> {
  return getJson<DocumentChunks>(`/api/documents/${id}/chunks`, signal)
}

export function searchKnowledge(query: string): Promise<SearchResponse> {
  return sendJson<SearchResponse>('POST', '/api/knowledge/search', { query })
}

export function askKnowledge(question: string): Promise<AskResponse> {
  return sendJson<AskResponse>('POST', '/api/knowledge/ask', { question })
}

export function fetchIndexStatus(signal?: AbortSignal): Promise<IndexStatus> {
  return getJson<IndexStatus>('/api/knowledge/reembed', signal)
}

/** Queue a re-embedding job (202), or get the one already queued or running. */
export function startReembed(): Promise<Job> {
  return sendJson<Job>('POST', '/api/knowledge/reembed', {})
}

export function fetchSimilarIncidents(
  incidentId: number,
  signal?: AbortSignal,
): Promise<SimilarIncidentsResponse> {
  return getJson<SimilarIncidentsResponse>(`/api/incidents/${incidentId}/similar`, signal)
}

// --- Sign-in and users (OPS-85, OPS-86) -------------------------------------------

/** Who is signed in, and whether sign-in is on at all. Never fails with 401. */
export async function fetchMe(signal?: AbortSignal): Promise<Me> {
  const me = await getJson<Me>('/api/auth/me', signal)
  // The access token may just have expired: a valid refresh cookie renews it.
  if (me.auth_enabled && me.user === null && !me.needs_first_admin && (await refreshSession())) {
    return getJson<Me>('/api/auth/me', signal)
  }
  return me
}

export function signIn(email: string, password: string): Promise<User> {
  return sendJson<User>('POST', '/api/auth/login', { email, password })
}

/** POST answering 204 (no body). */
async function sendNoContent(path: string, body?: unknown): Promise<void> {
  const response = await send(path, {
    method: 'POST',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json', ...CSRF_HEADERS },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!response.ok) throw await toApiError(response, path)
}

export function signOut(): Promise<void> {
  return sendNoContent('/api/auth/logout')
}

/** Change your own password. Ends all your sessions: sign in again afterwards. */
export function changeOwnPassword(currentPassword: string, newPassword: string): Promise<void> {
  return sendNoContent('/api/auth/password', {
    current_password: currentPassword,
    new_password: newPassword,
  })
}

export function fetchUsers(signal?: AbortSignal): Promise<ManagedUser[]> {
  return getJson<ManagedUser[]>('/api/users', signal)
}

export function createUser(data: {
  email: string
  password: string
  role: Role
  display_name?: string
}): Promise<ManagedUser> {
  return sendJson<ManagedUser>('POST', '/api/users', data)
}

export function updateUser(
  id: number,
  changes: { role?: Role; is_active?: boolean; display_name?: string },
): Promise<ManagedUser> {
  return sendJson<ManagedUser>('PATCH', `/api/users/${id}`, changes)
}

export function setUserPassword(id: number, password: string): Promise<void> {
  return sendNoContent(`/api/users/${id}/password`, { password })
}

// --- Personal API tokens (OPS-88) --------------------------------------------------

export function fetchApiTokens(signal?: AbortSignal): Promise<ApiToken[]> {
  return getJson<ApiToken[]>('/api/auth/tokens', signal)
}

/** `expiresInDays` null: the token never expires. */
export function createApiToken(
  name: string,
  expiresInDays: number | null,
  scopes: Permission[],
): Promise<NewApiToken> {
  return sendJson<NewApiToken>('POST', '/api/auth/tokens', {
    name,
    expires_in_days: expiresInDays,
    scopes,
  })
}

export function revokeApiToken(id: number): Promise<ApiToken> {
  return request<ApiToken>(`/api/auth/tokens/${id}`, { method: 'DELETE' })
}

// --- evaluation results (IIAPP-10, leads and admins) ---------------------------------

export function fetchEvaluationComparison(signal?: AbortSignal): Promise<Comparison> {
  return getJson<Comparison>('/api/evaluation/comparison', signal)
}

export function fetchEvaluationRuns(signal?: AbortSignal): Promise<RunSummary[]> {
  return getJson<RunSummary[]>('/api/evaluation/runs', signal)
}

export function fetchEvaluationRun(runId: string, signal?: AbortSignal): Promise<RunDetail> {
  return getJson<RunDetail>(`/api/evaluation/runs/${encodeURIComponent(runId)}`, signal)
}
