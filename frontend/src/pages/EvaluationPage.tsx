import { useState } from 'react'

import { useCan } from '../auth/auth'
import { LoadError } from '../components/LoadError'
import {
  useEvaluationComparison,
  useEvaluationRun,
  useEvaluationRuns,
} from '../hooks/useEvaluation'
import type { MetricRow, RunDetail, RunSummary } from '../types/evaluation'
import { formatTime } from '../utils/format'
import { formatMetric } from '../utils/metrics'

/**
 * Evaluation results (IIAPP-10, leads and admins): how good the investigations
 * are, measured on 24 synthetic incidents with a known root cause and on the
 * golden knowledge-base questions. Runs are made on the command line
 * (`python -m app.ai.evaluation.full`); this page only reads them.
 */
export function EvaluationPage() {
  const allowed = useCan('eval:run')
  if (!allowed) {
    return (
      <section>
        <h1>Evaluation</h1>
        <p role="alert">Only leads and admins can see the evaluation results.</p>
      </section>
    )
  }
  return <EvaluationResults />
}

function EvaluationResults() {
  const comparison = useEvaluationComparison()
  const runs = useEvaluationRuns()
  const [selected, setSelected] = useState<string | null>(null)

  return (
    <section>
      <h1>Evaluation</h1>
      <p className="muted">
        Each run investigates the 24 synthetic scenarios and asks the golden knowledge-base
        questions, then scores the answers against the answer key. Make a new run with{' '}
        <code>python -m app.ai.evaluation.full</code> (see docs/evaluation.md). “n/a”: not measured
        in that run.
      </p>

      <h2>Latest: v1 baseline, single agent, multi-agent</h2>
      {comparison.isPending && <p role="status">Loading the comparison…</p>}
      {comparison.isError && (
        <LoadError error={comparison.error} onRetry={() => void comparison.refetch()} />
      )}
      {comparison.data &&
        (comparison.data.single || comparison.data.multi ? (
          <>
            <p className="muted">
              Baseline <code>{comparison.data.baseline_name}</code>
              {comparison.data.single && <> · single {runLabel(comparison.data.single)}</>}
              {comparison.data.multi && <> · multi {runLabel(comparison.data.multi)}</>}
            </p>
            <MetricTable
              rows={comparison.data.rows}
              columns={['v1 baseline', 'Single agent', 'Multi-agent']}
            />
          </>
        ) : (
          <p className="empty">No saved runs yet.</p>
        ))}

      <h2>All runs</h2>
      {runs.isPending && <p role="status">Loading runs…</p>}
      {runs.isError && <LoadError error={runs.error} onRetry={() => void runs.refetch()} />}
      {runs.data && runs.data.length === 0 && <p className="empty">No saved runs yet.</p>}
      {runs.data && runs.data.length > 0 && (
        <RunList runs={runs.data} selected={selected} onSelect={setSelected} />
      )}
      {selected && <RunDetailView runId={selected} />}
    </section>
  )
}

function runLabel(run: RunSummary) {
  return `${run.run_id} (${run.provider ?? '?'}/${run.model ?? '?'}, ${run.prompt_version ?? '?'})`
}

/** Metric rows grouped by section, one value column per run. */
function MetricTable({ rows, columns }: { rows: MetricRow[]; columns: string[] }) {
  const sections = [...new Set(rows.map((row) => row.section))]
  return (
    <>
      {sections.map((section) => (
        <div className="table-wrap" key={section}>
          <table className="table">
            <caption>{section}</caption>
            <thead>
              <tr>
                <th scope="col">Metric</th>
                {columns.map((column) => (
                  <th scope="col" key={column}>
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows
                .filter((row) => row.section === section)
                .map((row) => (
                  <tr key={row.key}>
                    <th scope="row">{row.label}</th>
                    {[row.baseline, ...row.values].map((value, index) => (
                      <td key={index}>{formatMetric(value, row.kind)}</td>
                    ))}
                  </tr>
                ))}
            </tbody>
          </table>
        </div>
      ))}
    </>
  )
}

function RunList(props: {
  runs: RunSummary[]
  selected: string | null
  onSelect: (runId: string) => void
}) {
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th scope="col">Run</th>
            <th scope="col">When</th>
            <th scope="col">Agents</th>
            <th scope="col">Model</th>
            <th scope="col">Prompt</th>
            <th scope="col">Scenarios</th>
            <th scope="col">Questions</th>
            <th scope="col">Citation validity</th>
            <th scope="col">Failed runs</th>
          </tr>
        </thead>
        <tbody>
          {props.runs.map((run) => (
            <tr key={run.run_id} className={run.run_id === props.selected ? 'row--selected' : ''}>
              <td>
                <button
                  type="button"
                  className="link-button"
                  aria-pressed={run.run_id === props.selected}
                  onClick={() => props.onSelect(run.run_id)}
                >
                  {run.run_id}
                </button>
              </td>
              <td className="nowrap">{formatTime(run.created_at)}</td>
              <td>{run.agent_mode === 'multi' ? 'multi-agent' : 'single agent'}</td>
              <td>
                {run.provider}/{run.model}
                {run.judge && ' + judge'}
              </td>
              <td>{run.prompt_version}</td>
              <td>{run.scenarios}</td>
              <td>{run.questions}</td>
              <td>{formatMetric(run.citation_validity, 'share')}</td>
              <td>{run.failed_runs ?? 'n/a'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function yesNo(value: boolean | null) {
  return value === null ? 'n/a' : value ? 'yes' : 'no'
}

function RunDetailView({ runId }: { runId: string }) {
  const run = useEvaluationRun(runId)
  return (
    <section aria-label={`Run ${runId}`} className="panel">
      <h2>Run {runId}</h2>
      {run.isPending && <p role="status">Loading the run…</p>}
      {run.isError && <LoadError error={run.error} onRetry={() => void run.refetch()} />}
      {run.data && <RunTables run={run.data} />}
    </section>
  )
}

function RunTables({ run }: { run: RunDetail }) {
  return (
    <>
      <p className="muted">
        {run.summary.agent_mode === 'multi' ? 'Multi-agent' : 'Single agent'} ·{' '}
        {runLabel(run.summary)}
      </p>
      <MetricTable rows={run.rows} columns={['v1 baseline', 'This run']} />

      <h3>Scenarios</h3>
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th scope="col">Scenario</th>
              <th scope="col">Status</th>
              <th scope="col">Root cause in top 3</th>
              <th scope="col">Citations valid</th>
              <th scope="col">Steps</th>
              <th scope="col">Trajectory ok</th>
              <th scope="col">Sensitive values leaked</th>
            </tr>
          </thead>
          <tbody>
            {run.scenarios.map((scenario) => (
              <tr key={scenario.name}>
                <th scope="row" className="mono">
                  {scenario.name}
                </th>
                <td>{scenario.status}</td>
                <td>{yesNo(scenario.top3)}</td>
                <td>{formatMetric(scenario.citation_score, 'share')}</td>
                <td title={scenario.trajectory.join(' → ')}>{scenario.steps ?? 'n/a'}</td>
                <td>{yesNo(scenario.trajectory_ok)}</td>
                <td>{scenario.pii_leaks ?? 'n/a'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {run.questions.length > 0 && (
        <>
          <h3>Golden knowledge-base questions</h3>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Question</th>
                  <th scope="col">Expected</th>
                  <th scope="col">Got</th>
                  <th scope="col">Right behaviour</th>
                  <th scope="col">MRR</th>
                  <th scope="col">Context recall (IDs)</th>
                  <th scope="col">Faithfulness</th>
                </tr>
              </thead>
              <tbody>
                {run.questions.map((question) => (
                  <tr key={question.id}>
                    <th scope="row" className="mono">
                      {question.id}
                    </th>
                    <td>{question.answerable ? 'an answer' : 'a refusal'}</td>
                    <td>{question.status}</td>
                    <td>{yesNo(question.correct_behaviour)}</td>
                    <td>{formatMetric(question.mrr, 'ratio')}</td>
                    <td>{formatMetric(question.id_context_recall, 'share')}</td>
                    <td>{formatMetric(question.faithfulness, 'ratio')}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </>
  )
}
