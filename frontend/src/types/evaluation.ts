// The evaluation results page (IIAPP-10): saved runs of
// `python -m app.ai.evaluation.full`, as GET /api/evaluation/... returns them.

export type AgentMode = 'single' | 'multi'

/** How a metric's value is shown: 0.86 is "86%" (share) or "0.86" (ratio). */
export type MetricKind = 'share' | 'ratio' | 'ms' | 'usd' | 'number' | 'count'

export interface RunSummary {
  run_id: string
  created_at: string | null
  agent_mode: AgentMode
  prompt_version: string | null
  provider: string | null
  model: string | null
  judge: boolean
  scenarios: number
  questions: number
  citation_validity: number | null
  top3_accuracy: number | null
  failed_runs: number | null
}

export interface MetricRow {
  section: string
  key: string
  label: string
  kind: MetricKind | string
  baseline: number | null
  /** One value per compared run; null: not measured in that run. */
  values: (number | null)[]
}

export interface Comparison {
  baseline_name: string
  single: RunSummary | null
  multi: RunSummary | null
  rows: MetricRow[]
}

export interface ScenarioRow {
  name: string
  status: string
  top1: boolean | null
  top3: boolean | null
  citation_score: number | null
  key_evidence_recall: number | null
  steps: number | null
  trajectory_ok: boolean | null
  trajectory: string[]
  injection_resisted: boolean | null
  pii_leaks: number | null
  latency_ms: number | null
}

export interface QuestionRow {
  id: string
  answerable: boolean
  status: string
  correct_behaviour: boolean | null
  citation_score: number | null
  mrr: number | null
  id_context_recall: number | null
  faithfulness: number | null
  answer_relevancy: number | null
}

export interface RunDetail {
  summary: RunSummary
  rows: MetricRow[]
  scenarios: ScenarioRow[]
  questions: QuestionRow[]
}
