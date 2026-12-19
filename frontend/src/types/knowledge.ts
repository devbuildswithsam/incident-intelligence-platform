// Knowledge base types (OPS-44). They mirror the backend schemas in
// backend/app/schemas/document.py, knowledge.py and similar_incident.py.

import type { JobStatus, JobStep } from './investigation'
import type { GuardrailEntry } from './guardrails'

export const DOCUMENT_CATEGORIES = ['sop', 'rca', 'guide', 'technical', 'other'] as const
export type DocumentCategory = (typeof DOCUMENT_CATEGORIES)[number]

export const DOCUMENT_CATEGORY_LABELS: Record<DocumentCategory, string> = {
  sop: 'SOP / runbook',
  rca: 'Past RCA report',
  guide: 'Troubleshooting guide',
  technical: 'Technical documentation',
  other: 'Other',
}

/** The backend accepts these (DocumentService); it checks the content again. */
export const DOCUMENT_EXTENSIONS = ['.pdf', '.txt', '.md', '.markdown'] as const

export type DocumentStatus = 'uploaded' | 'processing' | 'ready' | 'failed'

export interface Job {
  id: number
  type: string
  status: JobStatus
  incident_id: number | null
  error: string | null
  attempts: number
  created_at: string
  started_at: string | null
  finished_at: string | null
  heartbeat_at: string | null
  steps: JobStep[]
}

export interface KnowledgeDocument {
  id: number
  title: string
  original_name: string
  file_type: 'pdf' | 'txt' | 'md'
  category: DocumentCategory
  content_type: string
  size_bytes: number
  sha256: string
  status: DocumentStatus
  page_count: number | null
  char_count: number | null
  redaction_counts: Record<string, number> | null
  error: string | null
  job_id: number | null
  uploaded_at: string
  processed_at: string | null
}

export interface EmbeddingModel {
  provider: string
  model: string
  model_version: string
  dimension: number
}

/** A row of GET /api/documents: counts and model in the current embedding configuration. */
export interface DocumentListItem extends KnowledgeDocument {
  chunk_count: number
  embedded_chunk_count: number
  embedding_model: EmbeddingModel | null
}

/** GET /api/documents/{id}: the document and its ingestion job's steps. */
export interface DocumentDetail extends KnowledgeDocument {
  job: Job | null
  chunk_count: number
  embedded_chunk_count: number
}

export interface EmbeddingConfig extends EmbeddingModel {
  id: number
  fingerprint: string
  chunking_version: string
  status: 'building' | 'active' | 'retired'
  created_at: string
  activated_at: string | null
}

export interface DocumentChunk {
  id: number
  chunk_index: number
  section: string | null
  page: number | null
  char_start: number
  char_end: number
  text: string
  embedded: boolean
  created_at: string
  embedded_at: string | null
}

export interface DocumentChunks {
  document_id: number
  embedding_config: EmbeddingConfig | null
  chunks: DocumentChunk[]
}

// --- Search and ask (OPS-40) ---------------------------------------------------------

export interface SearchHit {
  evidence_id: string // EV-DOC-<document>#c<chunk>
  chunk_id: number
  document_id: number
  document_title: string
  document_category: DocumentCategory
  chunk_index: number
  section: string | null // heading path (Markdown)
  page: number | null // page number (PDF)
  text: string // redacted
  score: number
  keyword_coverage: number
  relevant: boolean
}

export type SearchStatus = 'ok' | 'insufficient_evidence' | 'reindexing'

export interface SearchResponse {
  query: string
  redactions: Record<string, number>
  status: SearchStatus
  message: string | null
  embedding_config: EmbeddingConfig | null
  top_k: number
  min_score: number
  min_keyword_coverage: number
  results: SearchHit[]
}

export type AnswerStatus = 'answered' | 'unsupported' | 'insufficient_evidence' | 'reindexing'

export interface AskResponse {
  question: string
  status: AnswerStatus
  answer: string
  message: string | null
  citations: SearchHit[]
  invalid_citations: { evidence_id: string; reason: string }[]
  citation_score: number | null
  sources: SearchHit[]
  search: SearchResponse
  provider: string | null
  model: string | null
  prompt_version: string | null
  repaired: boolean
  /** IIAPP-8: what the guardrails removed from the passages or the answer. */
  guardrails: GuardrailEntry[]
}

// --- Re-embedding status (OPS-43) ----------------------------------------------------

export interface IndexConfig extends EmbeddingConfig {
  retired_at: string | null
  chunks: number
  embedded_chunks: number
}

export interface IndexStatus {
  settings_fingerprint: string
  rebuild_needed: boolean
  message: string
  active: IndexConfig | null
  target: IndexConfig | null
  configs: IndexConfig[]
  job: Job | null
}

// --- Similar incidents (OPS-41) ------------------------------------------------------

export interface SimilarIncident {
  evidence_id: string // EV-INC-<number>
  incident_id: number
  key: string
  title: string
  status: string
  affected_system: string
  resolved_at: string | null
  score: number
  similarity: number
  resolution_boost: number
  has_validated_resolution: boolean
  resolution_summary: string | null
  confirmed_root_cause_id: number | null
  confirmed_root_cause: string | null
}

export interface SimilarIncidentsResponse {
  incident_id: number
  key: string
  status: 'ok' | 'no_matches' | 'reindexing'
  message: string | null
  embedding_config: EmbeddingConfig | null
  top_k: number
  min_score: number
  resolution_boost: number
  profile: string
  embedded_now: boolean
  results: SimilarIncident[]
}
