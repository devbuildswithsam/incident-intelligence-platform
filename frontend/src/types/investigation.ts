// Types for AI investigations (P3). They mirror backend/app/schemas/investigation.py,
// root_cause.py, pending_action.py and backend/app/ai/rca_schema.py / citations.py.

import type { McpToolCall, ToolEvidence } from './mcp'
import type { GuardrailEntry } from './guardrails'

/** `waiting`: a step asked the engineer something; nothing runs until the answer (OPS-64). */
export type JobStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'waiting'
/** `skipped`: not needed this time, the message says why (OPS-62). */
export type StepStatus = 'pending' | 'running' | 'succeeded' | 'failed' | 'skipped' | 'waiting'

export interface JobStep {
  position: number
  name: string
  status: StepStatus
  started_at: string | null
  finished_at: string | null
  message: string | null
}

export type Confidence = 'low' | 'medium' | 'high'

export interface RcaReport {
  summary: string
  timeline: { time: string; description: string; evidence_ids: string[] }[]
  findings: { statement: string; evidence_ids: string[] }[]
  suspected_causes: {
    title: string
    explanation: string
    confidence: Confidence
    status: 'suspected'
    evidence_ids: string[]
  }[]
  missing_evidence: { description: string; how_to_get: string | null }[]
  recommended_checks: { action: string; reason: string | null; evidence_ids: string[] }[]
}

export type ReportSection = 'timeline' | 'findings' | 'suspected_causes' | 'recommended_checks'

export interface CitationItem {
  section: ReportSection
  index: number
  valid_ids: string[]
  invalid: { evidence_id: string; reason: string }[]
  supported: boolean
}

export interface CitationCheck {
  score: number | null
  total_citations: number
  valid_citations: number
  claims: number
  unsupported_claims: number
  items: CitationItem[]
}

export interface RcaReportRecord {
  id: number
  schema_version: string
  prompt_version: string
  provider: string
  model: string
  evidence_hash: string
  repaired: boolean
  created_at: string
  content: RcaReport
  citation_score: number | null
  citation_check: CitationCheck | null
}

export const ROOT_CAUSE_STATUSES = [
  'suspected',
  'under_investigation',
  'confirmed',
  'rejected',
] as const
export type RootCauseStatus = (typeof ROOT_CAUSE_STATUSES)[number]

export const ROOT_CAUSE_STATUS_LABELS: Record<RootCauseStatus, string> = {
  suspected: 'Suspected',
  under_investigation: 'Under investigation',
  confirmed: 'Confirmed',
  rejected: 'Rejected',
}

/** Same table as ALLOWED in backend/app/services/root_cause_service.py. */
export const ROOT_CAUSE_TRANSITIONS: Record<RootCauseStatus, RootCauseStatus[]> = {
  suspected: ['under_investigation', 'confirmed', 'rejected'],
  under_investigation: ['suspected', 'confirmed', 'rejected'],
  confirmed: ['under_investigation'],
  rejected: ['under_investigation'],
}

/** Confirming or rejecting needs a note (the backend checks too). */
export const NOTE_REQUIRED: RootCauseStatus[] = ['confirmed', 'rejected']

export interface RootCause {
  id: number
  incident_id: number
  investigation_id: number | null
  report_index: number | null
  title: string
  description: string
  confidence: string | null
  source: 'ai' | 'engineer'
  status: RootCauseStatus
  evidence_ids: string[]
  unsupported: boolean
  status_note: string | null
  status_changed_by: string | null
  status_changed_at: string | null
  created_by: string
  created_at: string
}

/** A knowledge base passage or past incident an investigation found (OPS-42).
 * `text` is the redacted text the model was shown. */
export interface RetrievedItem {
  evidence_id: string
  kind: 'document' | 'incident'
  title: string
  where: string
  text: string
  score: number
  document_id: number | null
  chunk_index: number | null
  incident_id: number | null
  external_ref: string | null
  has_resolution: boolean
}

export interface RetrievalStep {
  status: 'ok' | 'none_found' | 'skipped'
  message: string
  query: string | null
  items: RetrievedItem[]
  excluded: { evidence_id: string; reason: string }[]
}

/** What "search knowledge" and "find similar incidents" found; `in_pack` went to the model. */
export interface Retrieval {
  knowledge_search: RetrievalStep | null
  similar_incidents: RetrievalStep | null
  budget_chars: number
  used_chars: number
  in_pack: string[]
  left_out: string[]
}

export type EvidenceLevel = 'none' | 'thin' | 'enough'

export interface EvidenceGap {
  kind: string
  description: string
  how_to_get: string | null
}

/** What the investigation had to work with, and the gaps found. Rules, not the AI (OPS-62). */
export interface EvidenceCheck {
  level: EvidenceLevel
  parsed_files: number
  pending_files: string[]
  failed_files: string[]
  error_lines: number
  error_groups: number
  markers: number
  knowledge_documents: number
  gaps: EvidenceGap[]
}

/** The report written without a model when there was nothing to analyse (OPS-62). */
export const NO_ANALYSIS_MODEL = 'evidence-check'

/** One of the two attempts when a weak first report got a second pass (OPS-63). */
export interface Attempt {
  number: number
  provider: string | null
  model: string | null
  citation_score: number | null
  claims: number | null
  unsupported_claims: number | null
  /** True: this attempt is the investigation's report. */
  kept: boolean
  /** Attempt 2: the log lines added for it. */
  extra_lines: number | null
  /** Attempt 2 failed, so the first report was kept. */
  error: string | null
  /** The report that was not kept (null for the kept one: that's `report`). */
  report: RcaReport | null
  citation_check: CitationCheck | null
}

/** What a waiting investigation asks the engineer (OPS-64). */
export interface Question {
  step: string
  question: string
  options: { id: string; label: string }[]
  /** Chosen automatically at the deadline. */
  default: string
  asked_at: string
  deadline: string
}

export interface Investigation {
  id: number
  incident_id: number
  created_by: string
  created_at: string
  prompt_version: string
  /** IIAPP-7: one agent, or a supervisor with specialist agents (AGENT_MODE). */
  agent_mode: 'single' | 'multi'
  /** IIAPP-8: what the guardrails removed from the evidence or the report. */
  guardrails: GuardrailEntry[]
  provider: string | null
  model: string | null
  evidence_hash: string | null
  evidence_chars: number | null
  evidence_truncated: boolean | null
  /** OPS-42; null for rca_v1 investigations and older ones. */
  retrieval: Retrieval | null
  /** OPS-62; null for investigations made before the evidence check. */
  evidence_check: EvidenceCheck | null
  /** OPS-63: both attempts when a weak first report got a second pass, else null. */
  attempts: Attempt[] | null
  /** OPS-64: the open question while the status is `waiting`, else null. */
  question: Question | null
  /** OPS-71: the external tool calls it made, and which results the model saw. */
  tool_calls: McpToolCall[]
  tool_evidence: ToolEvidence | null
  job_id: number | null
  status: JobStatus | null
  error: string | null
  steps: JobStep[]
  report: RcaReportRecord | null
  root_causes: RootCause[]
}

export type ActionType = 'work_note' | 'jira_defect' | 'incident_update' | 'mcp_tool'
export type ActionStatus = 'draft' | 'approved' | 'rejected' | 'executed' | 'failed'

export const ACTION_TYPE_LABELS: Record<ActionType, string> = {
  work_note: 'Work note',
  jira_defect: 'Jira defect',
  incident_update: 'Incident update',
  mcp_tool: 'External tool (write)',
}

export interface WorkNotePayload {
  text: string
}

export interface JiraDefectPayload {
  summary: string
  description: string
  priority?: string | null
  labels?: string[]
}

/** OPS-72: a call to an external MCP write tool, run only once approved. */
export interface McpToolPayload {
  server: string
  tool: string
  arguments: Record<string, unknown>
  reason?: string | null
}

export interface PendingAction {
  id: number
  incident_id: number
  investigation_id: number | null
  type: ActionType
  target_system: string
  payload: Record<string, unknown>
  status: ActionStatus
  created_by: string
  created_at: string
  updated_at: string
  approved_by: string | null
  approved_at: string | null
  rejected_by: string | null
  rejected_at: string | null
  rejection_note: string | null
  executed_by: string | null
  executed_at: string | null
  executor: string | null
  result: Record<string, unknown> | null
  error: string | null
}

// --- Feedback and validated resolutions (OPS-33) -------------------------------------

export const RATINGS = ['useful', 'partly', 'not_useful'] as const
export type Rating = (typeof RATINGS)[number]

export const RATING_LABELS: Record<Rating, string> = {
  useful: 'Useful',
  partly: 'Partly useful',
  not_useful: 'Not useful',
}

export interface ReportFeedback {
  id: number
  report_id: number | null
  incident_id: number
  rating: Rating
  comment: string | null
  schema_version: string
  prompt_version: string
  model: string
  created_by: string
  created_at: string
}

export interface PromptFeedbackSummary {
  prompt_version: string
  useful: number
  partly: number
  not_useful: number
  total: number
  useful_share: number
}

export interface ValidatedResolution {
  id: number
  incident_id: number
  text: string
  root_cause_id: number | null
  created_by: string
  created_at: string
  updated_by: string
  updated_at: string
}
