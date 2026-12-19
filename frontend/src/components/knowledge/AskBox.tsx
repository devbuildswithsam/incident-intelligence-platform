import { useAskKnowledge } from '../../hooks/useKnowledge'
import type { AskResponse, SearchHit } from '../../types/knowledge'
import { formatScore } from '../../utils/score'
import { GuardrailNotice } from '../GuardrailNotice'
import { QueryForm } from './QueryForm'
import { plainSnippet, splitAnswer, whereOf } from './passages'

/**
 * Ask a question; the AI answers from the knowledge base only and cites its
 * passages. The answer is untrusted text: it is shown as plain text, and only
 * its [EV-DOC-…] markers become buttons that open the cited passage.
 * When nothing relevant is found the backend doesn't call the model at all,
 * and this says so plainly instead of showing a guess.
 */
export function AskBox(props: { onOpen: (hit: SearchHit) => void }) {
  const ask = useAskKnowledge()

  return (
    <section className="knowledge-box" aria-label="Ask the knowledge base">
      <h2>Ask</h2>
      <QueryForm
        id="knowledge-ask"
        label="Your question"
        placeholder="e.g. How do I recover the payment gateway when the DB pool is exhausted?"
        button="Ask"
        pendingButton="Thinking…"
        pending={ask.isPending}
        multiline
        onSubmit={(text) => ask.mutate(text)}
      />
      {ask.isError && (
        <p role="alert" className="form-error">
          Could not get an answer: {ask.error.message}
        </p>
      )}
      {ask.data && <Answer answer={ask.data} onOpen={props.onOpen} />}
    </section>
  )
}

function Answer({ answer, onOpen }: { answer: AskResponse; onOpen: (hit: SearchHit) => void }) {
  if (answer.status === 'insufficient_evidence') {
    return (
      <div role="status" className="panel answer answer--empty">
        <strong>Not enough evidence in the knowledge base to answer this.</strong>
        <p>
          {answer.message ?? 'No passage was relevant enough, so the AI was not asked to guess.'}
        </p>
        <p className="muted">Try other words, or upload the SOP that covers it.</p>
      </div>
    )
  }
  if (answer.status === 'reindexing') {
    return (
      <div role="status" className="panel answer">
        <strong>The knowledge base is being re-indexed.</strong>
        <p>{answer.message ?? 'Try again in a moment.'}</p>
      </div>
    )
  }

  // Number the valid citations 1, 2, 3… in the order the backend lists them.
  const cited = new Map(answer.citations.map((hit, index) => [hit.evidence_id, { hit, index }]))
  const invalid = new Map(answer.invalid_citations.map((c) => [c.evidence_id, c.reason]))

  return (
    <div role="status" className="panel answer">
      {answer.status === 'unsupported' && (
        <p className="warning">
          ⚠ Unsupported: {answer.message ?? 'the answer cites none of the passages it was shown.'}
        </p>
      )}
      <p className="answer__text">
        {splitAnswer(answer.answer).map((part, position) =>
          part.kind === 'text' ? (
            <span key={position}>{plainSnippet(part.text)}</span>
          ) : (
            <span key={position} className="answer__citations">
              {part.ids.map((id) => {
                const found = cited.get(id)
                if (found) {
                  return (
                    <button
                      key={id}
                      type="button"
                      className="citation citation--reference"
                      title={`${id}: ${found.hit.document_title} ${whereOf(found.hit)}`}
                      aria-label={`Open source ${found.index + 1}: ${found.hit.document_title}`}
                      onClick={() => onOpen(found.hit)}
                    >
                      [{found.index + 1}]
                    </button>
                  )
                }
                return (
                  <span
                    key={id}
                    className="citation citation--invalid"
                    title={invalid.get(id) ?? 'Not one of the passages the AI was shown'}
                  >
                    <s>{id}</s>
                  </span>
                )
              })}
            </span>
          ),
        )}
      </p>
      {answer.status === 'answered' && answer.message && <p className="muted">{answer.message}</p>}
      <GuardrailNotice entries={answer.guardrails ?? []} />
      {answer.citations.length > 0 && (
        <>
          <h3>Sources</h3>
          <ol className="report__list">
            {answer.citations.map((hit) => (
              <li key={hit.evidence_id}>
                <button type="button" className="link-button" onClick={() => onOpen(hit)}>
                  {hit.document_title}
                  {whereOf(hit) && ` · ${whereOf(hit)}`}
                </button>{' '}
                <span className="muted">
                  {hit.evidence_id} · score {formatScore(hit.score)}
                </span>
              </li>
            ))}
          </ol>
        </>
      )}
      <p className="muted">
        AI-generated from the knowledge base
        {answer.model && ` (${answer.provider ?? 'provider'}/${answer.model})`}. Check the sources
        before acting on it.
      </p>
    </div>
  )
}
