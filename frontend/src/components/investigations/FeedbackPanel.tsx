import { Can } from '../../auth/Can'
import { useState } from 'react'

import { useFeedbackSummary, useReportFeedback, useSendFeedback } from '../../hooks/useFeedback'
import {
  RATINGS,
  RATING_LABELS,
  type Rating,
  type RcaReportRecord,
} from '../../types/investigation'
import { formatTime } from '../../utils/format'

/**
 * "Was this report useful?" Engineers rate it (useful / partly / not useful)
 * with an optional comment. Ratings are kept per prompt version and model,
 * so prompts can be compared (see FeedbackSummary).
 */
export function FeedbackPanel(props: { report: RcaReportRecord; incidentId: number }) {
  const feedback = useReportFeedback(props.report.id)
  const send = useSendFeedback(props.report.id, props.incidentId)
  const [rating, setRating] = useState<Rating | null>(null)
  const [comment, setComment] = useState('')

  return (
    <section aria-labelledby={`feedback-${props.report.id}`} className="feedback">
      <h3 id={`feedback-${props.report.id}`}>Was this report useful?</h3>
      <Can permission="incident:write">
        <form
          aria-label="Rate this report"
          onSubmit={(event) => {
            event.preventDefault()
            if (!rating) return
            send.mutate(
              { rating, comment: comment.trim() || null },
              {
                onSuccess: () => {
                  setRating(null)
                  setComment('')
                },
              },
            )
          }}
        >
          <fieldset className="feedback__ratings">
            <legend>Rating</legend>
            {RATINGS.map((value) => (
              <label key={value}>
                <input
                  type="radio"
                  name={`rating-${props.report.id}`}
                  value={value}
                  checked={rating === value}
                  onChange={() => setRating(value)}
                />{' '}
                {RATING_LABELS[value]}
              </label>
            ))}
          </fieldset>
          <div className="form-field">
            <label htmlFor={`feedback-comment-${props.report.id}`}>Comment (optional)</label>
            <textarea
              id={`feedback-comment-${props.report.id}`}
              rows={2}
              maxLength={2000}
              value={comment}
              onChange={(event) => setComment(event.target.value)}
            />
          </div>
          {send.isError && (
            <p role="alert" className="form-error">
              {send.error.message}
            </p>
          )}
          <button type="submit" disabled={!rating || send.isPending}>
            {send.isPending ? 'Sending…' : 'Send feedback'}
          </button>
        </form>
      </Can>

      {feedback.isSuccess && feedback.data.length > 0 && (
        <ul className="feedback__list" aria-label="Feedback on this report">
          {feedback.data.map((item) => (
            <li key={item.id}>
              <strong>{RATING_LABELS[item.rating]}</strong>
              {item.comment && <> — “{item.comment}”</>}{' '}
              <span className="muted">
                {item.created_by}, {formatTime(item.created_at)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

/** Ratings per prompt version, across all incidents. */
export function FeedbackSummary() {
  const summary = useFeedbackSummary()
  if (!summary.isSuccess || summary.data.length === 0) return null
  return (
    <details className="feedback-summary">
      <summary>Feedback by prompt version</summary>
      <div className="scroll-x">
        <table>
          <caption className="muted">
            How engineers rated the reports of each prompt version
          </caption>
          <thead>
            <tr>
              <th scope="col">Prompt</th>
              <th scope="col">Useful</th>
              <th scope="col">Partly</th>
              <th scope="col">Not useful</th>
              <th scope="col">Total</th>
              <th scope="col">Useful share</th>
            </tr>
          </thead>
          <tbody>
            {summary.data.map((row) => (
              <tr key={row.prompt_version}>
                <th scope="row">{row.prompt_version}</th>
                <td>{row.useful}</td>
                <td>{row.partly}</td>
                <td>{row.not_useful}</td>
                <td>{row.total}</td>
                <td>{Math.round(row.useful_share * 100)}%</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  )
}
