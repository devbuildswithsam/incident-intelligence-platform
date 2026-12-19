import { Can } from '../../auth/Can'
import { useState } from 'react'

import {
  isRunning,
  isWaiting,
  useInvestigations,
  useRetryInvestigation,
  useStartInvestigation,
} from '../../hooks/useInvestigations'
import { type Investigation, type JobStep, NO_ANALYSIS_MODEL } from '../../types/investigation'
import { formatTime } from '../../utils/format'
import { JobSteps } from '../JobSteps'
import { ActionsPanel } from './ActionsPanel'
import { FeedbackSummary } from './FeedbackPanel'
import { QuestionPanel } from './QuestionPanel'
import { ReportView } from './ReportView'
import { GuardrailNotice } from '../GuardrailNotice'

const STEP_LABELS: Record<string, string> = {
  collect: 'Collect the incident data',
  check_evidence: 'Check what evidence there is',
  ask_engineer: 'Ask you about gaps in the evidence',
  search_knowledge: 'Search the knowledge base',
  similar_incidents: 'Find similar past incidents',
  preprocess: 'Build the redacted evidence summary',
  analyse: 'Ask the AI model',
  validate: 'Check the answer and its citations',
  refine_retrieve: 'Weak report: fetch more evidence',
  refine_analyse: 'Weak report: ask the AI once more',
  report: 'Save the report',
  // The multi-agent investigation (IIAPP-7): a supervisor picks the next agent.
  supervisor: 'Choose the next agent',
  log_analyst: 'Read the logs and check the evidence',
  engineer_question: 'Ask you about gaps in the evidence',
  knowledge_agent: 'Search the knowledge base and similar incidents',
  tools_agent: 'Ask the monitoring tools and integrations',
  rca_writer: 'Write the cited report with the AI model',
  critic: 'Review the report and its citations',
  rca_revision: 'Revise the report after the review',
}

/**
 * Who runs each step of the multi-agent investigation (IIAPP-10), and the only
 * tools that agent may use (app/agents/toolbox.py). In single mode one
 * investigator does every step.
 */
const AGENTS: Record<string, { name: string; tools: string }> = {
  supervisor: { name: 'Supervisor', tools: 'no tools: it only routes' },
  log_analyst: { name: 'Log analyst', tools: 'logs, asking the engineer' },
  engineer_question: { name: 'Log analyst', tools: 'logs, asking the engineer' },
  knowledge_agent: { name: 'Knowledge agent', tools: 'knowledge search, similar incidents' },
  tools_agent: { name: 'Tools agent', tools: 'MCP read tools, integrations (read only)' },
  rca_writer: { name: 'RCA writer', tools: 'logs, the AI model' },
  rca_revision: { name: 'RCA writer', tools: 'logs, the AI model' },
  critic: { name: 'Critic', tools: 'no tools: it reads the report and the citation check' },
  report: { name: 'Supervisor', tools: 'no tools: it only routes' },
}
const AGENT_NAMES = Object.fromEntries(
  Object.entries(AGENTS).map(([step, agent]) => [step, agent.name]),
)

/**
 * The Investigations tab: start the AI analysis, follow its steps live, read
 * the report, decide on the suspected causes and approve drafted actions.
 * Earlier investigations stay available, to compare models and prompts.
 */
export function InvestigationsTab({ incidentId }: { incidentId: number }) {
  const investigations = useInvestigations(incidentId)
  const start = useStartInvestigation(incidentId)
  const [selectedId, setSelectedId] = useState<number | null>(null)

  const list = investigations.data ?? []
  const selected = list.find((i) => i.id === selectedId) ?? list[0]
  const running = list.some(isRunning)
  const waiting = list.some(isWaiting)

  return (
    <div className="investigations">
      <div className="investigations__bar">
        <Can permission="investigation:run">
          <button
            type="button"
            disabled={running || waiting || start.isPending}
            onClick={() =>
              start.mutate(undefined, { onSuccess: (created) => setSelectedId(created.id) })
            }
          >
            {running
              ? 'Investigation running…'
              : waiting
                ? 'Waiting for your answer…'
                : 'Investigate'}
          </button>
        </Can>
        <span className="muted">
          The AI reads the redacted evidence, related SOPs and similar past incidents, and suggests
          causes. You decide.
        </span>
      </div>
      {start.isError && (
        <p role="alert" className="form-error">
          {start.error.message}
        </p>
      )}

      {investigations.isPending && <p role="status">Loading investigations…</p>}
      {investigations.isError && (
        <div role="alert" className="panel panel--error">
          Could not load the investigations: {investigations.error.message}
        </div>
      )}
      {investigations.isSuccess && list.length === 0 && (
        <>
          <p className="muted">No investigations yet. Upload logs, then press Investigate.</p>
          {/* Engineers can still draft actions by hand, e.g. an external tool call (OPS-72). */}
          <ActionsPanel incidentId={incidentId} investigationId={null} />
        </>
      )}

      {selected && (
        <>
          {list.length > 1 && (
            <div className="form-field investigations__history">
              <label htmlFor="investigation-select">Report history</label>
              <select
                id="investigation-select"
                value={selected.id}
                onChange={(event) => setSelectedId(Number(event.target.value))}
              >
                {list.map((i) => (
                  <option key={i.id} value={i.id}>
                    #{i.id} · {formatTime(i.created_at)} · {i.model ?? 'model pending'} ·{' '}
                    {i.prompt_version} · {i.agent_mode === 'multi' ? 'multi-agent · ' : ''}
                    {i.status ?? 'unknown'}
                  </option>
                ))}
              </select>
            </div>
          )}
          <InvestigationView investigation={selected} />
        </>
      )}
      <FeedbackSummary />
    </div>
  )
}

function InvestigationView({ investigation }: { investigation: Investigation }) {
  const retry = useRetryInvestigation(investigation.incident_id)
  const report = investigation.report

  return (
    <section aria-label={`Investigation ${investigation.id}`}>
      <h2>
        Investigation #{investigation.id}{' '}
        <span className="muted">
          started {formatTime(investigation.created_at)} by {investigation.created_by}
        </span>
      </h2>

      {investigation.question && investigation.status === 'waiting' && (
        <QuestionPanel investigation={investigation} question={investigation.question} />
      )}

      {!report && (
        <Steps steps={investigation.steps} multi={investigation.agent_mode === 'multi'} />
      )}

      {investigation.status === 'failed' && (
        <div role="alert" className="panel panel--error">
          <p>The investigation failed: {investigation.error}</p>
          <Can permission="incident:write">
            {investigation.job_id !== null && (
              <button
                type="button"
                disabled={retry.isPending}
                onClick={() => investigation.job_id !== null && retry.mutate(investigation.job_id)}
              >
                {retry.isPending ? 'Retrying…' : 'Retry'}
              </button>
            )}
          </Can>
          {retry.isError && <p className="form-error">{retry.error.message}</p>}
        </div>
      )}

      {report && (
        <>
          <details className="investigation__steps">
            <summary>How it ran ({investigation.steps.length} steps)</summary>
            <Steps steps={investigation.steps} multi={investigation.agent_mode === 'multi'} />
          </details>
          <GuardrailNotice entries={investigation.guardrails ?? []} />
          <ReportView investigation={investigation} report={report} />
        </>
      )}

      <ActionsPanel
        incidentId={investigation.incident_id}
        // Nothing to draft from a report written without the AI (OPS-62).
        investigationId={report && report.model !== NO_ANALYSIS_MODEL ? investigation.id : null}
      />
    </section>
  )
}

function Steps({ steps, multi = false }: { steps: JobStep[]; multi?: boolean }) {
  if (!multi) return <JobSteps steps={steps} labels={STEP_LABELS} label="Investigation steps" />
  const agents = [...new Set(steps.map((step) => AGENTS[step.name]?.name).filter(Boolean))]
  return (
    <>
      <JobSteps
        steps={steps}
        labels={STEP_LABELS}
        agents={AGENT_NAMES}
        label="Investigation steps"
      />
      <h4>Who may use what</h4>
      <ul aria-label="Agents and their tools">
        {agents.map((name) => {
          const agent = Object.values(AGENTS).find((a) => a.name === name)
          return (
            <li key={name}>
              <strong>{name}</strong>: {agent?.tools}
            </li>
          )
        })}
      </ul>
    </>
  )
}
