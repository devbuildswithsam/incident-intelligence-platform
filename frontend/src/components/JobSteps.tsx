import type { JobStep, StepStatus } from '../types/investigation'

const STEP_ICONS: Record<StepStatus, string> = {
  pending: '○',
  running: '◐',
  succeeded: '✓',
  failed: '✗',
  skipped: '–',
  waiting: '?',
}

/**
 * A background job's steps with their status and message, e.g. the AI
 * investigation or a document's ingestion. `labels` turns step names into
 * readable text ("embed" -> "Embed the chunks").
 */
export function JobSteps(props: {
  steps: JobStep[]
  labels: Record<string, string>
  label: string
}) {
  return (
    <ol className="steps" aria-label={props.label}>
      {props.steps.map((step) => (
        <li key={step.position} className={`steps__item steps__item--${step.status}`}>
          <span aria-hidden="true">{STEP_ICONS[step.status]}</span>{' '}
          <strong>{props.labels[step.name] ?? step.name}</strong>{' '}
          <span className="muted">({step.status})</span>
          {step.message && <p className="steps__message muted">{step.message}</p>}
        </li>
      ))}
    </ol>
  )
}
