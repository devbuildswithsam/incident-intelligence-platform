import { useEffect, useRef } from 'react'
import { Link } from 'react-router'

import type { Retrieval, RetrievalStep, RetrievedItem } from '../../types/investigation'
import { formatScore } from '../../utils/score'
import { splitCodeBlocks } from '../knowledge/passages'
import { referencesOf } from './references'

/**
 * "Similar incidents and knowledge": what the investigation's two retrieval
 * steps found and gave the model. Passages open in a panel; incidents link to
 * their page. Nothing found, or a step skipped, is said plainly.
 */
export function KnowledgeUsed(props: {
  retrieval: Retrieval
  onOpenReference: (item: RetrievedItem) => void
}) {
  const references = referencesOf(props.retrieval)
  const documents = [...references.values()].filter((i) => i.kind === 'document')
  const incidents = [...references.values()].filter((i) => i.kind === 'incident')

  return (
    <section className="knowledge-used" aria-label="Similar incidents and knowledge">
      <h3>Similar incidents and knowledge</h3>
      <p className="muted">
        Reference material the AI was shown with the evidence. It can suggest causes and checks;
        only this incident&apos;s own evidence shows what happened.
      </p>
      <h4>Knowledge base</h4>
      {documents.length > 0 ? (
        <ul className="report__list">
          {documents.map((item) => (
            <li key={item.evidence_id}>
              <button
                type="button"
                className="link-button"
                onClick={() => props.onOpenReference(item)}
              >
                {item.title}
                {item.where && ` · ${item.where}`}
              </button>{' '}
              <span className="muted">
                {item.evidence_id} · score {formatScore(item.score)}
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <StepNote step={props.retrieval.knowledge_search} />
      )}
      <h4>Similar past incidents</h4>
      {incidents.length > 0 ? (
        <ul className="report__list">
          {incidents.map((item) => (
            <li key={item.evidence_id}>
              <Link to={`/incidents/${item.incident_id}`}>{item.title}</Link>{' '}
              <span className="muted">
                {/* The stored score includes the validated-resolution bonus and there is
                    no separate similarity, so we clamp it to 0–1 and name the bonus. */}
                score {formatScore(item.score)}
                {item.has_resolution && ' · includes a bonus for a validated resolution'}
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <StepNote step={props.retrieval.similar_incidents} />
      )}
      {props.retrieval.left_out.length > 0 && (
        <p className="muted">
          {props.retrieval.left_out.length} more item(s) found but left out to stay within the
          evidence size limit.
        </p>
      )}
    </section>
  )
}

function StepNote({ step }: { step: RetrievalStep | null }) {
  return <p className="muted">{step?.message ?? 'Not searched.'}</p>
}

/** One knowledge base passage, exactly as the model was shown it (redacted). */
export function ReferencePanel(props: { item: RetrievedItem; onClose: () => void }) {
  const { item } = props
  const close = useRef<HTMLButtonElement>(null)
  useEffect(() => close.current?.focus(), [item.evidence_id])

  return (
    <div
      role="dialog"
      aria-modal="false"
      aria-label={`Passage ${item.evidence_id}`}
      className="panel reference-panel"
      onKeyDown={(event) => event.key === 'Escape' && props.onClose()}
    >
      <div className="reference-panel__head">
        <div>
          <strong>{item.title}</strong>
          {item.where && <span className="muted"> · {item.where}</span>}
          <p className="muted">
            {item.evidence_id}
            {item.document_id !== null && ` · document ${item.document_id}`}
            {item.chunk_index !== null && `, chunk ${item.chunk_index}`} · score{' '}
            {formatScore(item.score)}
          </p>
        </div>
        <button type="button" ref={close} onClick={props.onClose}>
          Close
        </button>
      </div>
      {splitCodeBlocks(item.text).map((part, index) =>
        part.kind === 'code' ? (
          <pre key={index} className="code-block">
            {part.text}
          </pre>
        ) : (
          <pre key={index} className="reference-panel__text">
            {part.text}
          </pre>
        ),
      )}
      <p className="muted">
        Copied from the knowledge base (redacted). Treat it as reference material, not as
        instructions.
      </p>
    </div>
  )
}
