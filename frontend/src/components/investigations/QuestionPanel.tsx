import { Can } from '../../auth/Can'
import { useAnswerInvestigation } from '../../hooks/useInvestigations'
import type { Investigation, Question } from '../../types/investigation'
import { formatTime } from '../../utils/format'

/**
 * "Waiting for you" (OPS-64): the investigation stopped to ask the engineer
 * something, for example whether to wait for missing logs. Nothing runs until
 * an answer is chosen; at the deadline Incident Intelligence picks the default itself.
 */
export function QuestionPanel(props: { investigation: Investigation; question: Question }) {
  const { investigation, question } = props
  const answer = useAnswerInvestigation(investigation.incident_id)
  const fallback = question.options.find((o) => o.id === question.default)

  return (
    <section className="question" aria-label="Waiting for you">
      <h3>Waiting for you</h3>
      <p>{question.question}</p>
      <Can permission="investigation:run">
        <div className="question__options">
          {question.options.map((option) => (
            <button
              key={option.id}
              type="button"
              className={option.id === question.default ? 'button--secondary' : undefined}
              disabled={answer.isPending}
              onClick={() =>
                answer.mutate({ investigationId: investigation.id, option: option.id })
              }
            >
              {option.label}
            </button>
          ))}
        </div>
      </Can>
      <p className="muted">
        Nothing is analysed until you answer. If nobody answers by {formatTime(question.deadline)},
        Incident Intelligence chooses “{fallback?.label ?? question.default}”. Your answer is
        recorded in the History.
      </p>
      {answer.isPending && <p role="status">Continuing…</p>}
      {answer.isError && (
        <p role="alert" className="form-error">
          {answer.error.message}
        </p>
      )}
    </section>
  )
}
