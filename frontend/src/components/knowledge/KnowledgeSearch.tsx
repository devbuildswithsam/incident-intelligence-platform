import { useSearchKnowledge } from '../../hooks/useKnowledge'
import type { SearchHit } from '../../types/knowledge'
import { formatScore } from '../../utils/score'
import { QueryForm } from './QueryForm'
import { plainSnippet, whereOf } from './passages'

/**
 * Search the knowledge base: the closest passages, best first, with their
 * score. Passages under the relevance thresholds are listed too, marked
 * "weak match", so it's clear why "Ask" may find nothing to answer from.
 */
export function KnowledgeSearch(props: { onOpen: (hit: SearchHit) => void }) {
  const search = useSearchKnowledge()
  const data = search.data

  return (
    <section className="knowledge-box" aria-label="Search the knowledge base">
      <h2>Search</h2>
      <QueryForm
        id="knowledge-search"
        label="Find passages"
        placeholder="e.g. connection pool exhausted"
        button="Search"
        pendingButton="Searching…"
        pending={search.isPending}
        onSubmit={(text) => search.mutate(text)}
      />
      {search.isError && (
        <p role="alert" className="form-error">
          Search failed: {search.error.message}
        </p>
      )}
      {data && (
        <div role="status" aria-live="polite">
          {data.message && <p className="muted">{data.message}</p>}
          {data.results.length > 0 && (
            <ol className="search-results" aria-label="Search results">
              {data.results.map((hit) => (
                <li key={hit.evidence_id} className="search-results__item">
                  <button type="button" className="link-button" onClick={() => props.onOpen(hit)}>
                    {hit.document_title}
                    {whereOf(hit) && ` · ${whereOf(hit)}`}
                  </button>{' '}
                  <span className="muted">
                    {hit.evidence_id} · score {formatScore(hit.score)} · keywords{' '}
                    {Math.round(hit.keyword_coverage * 100)}%
                  </span>{' '}
                  {!hit.relevant && <span className="badge">weak match</span>}
                  <p className="search-results__text">{preview(hit.text)}</p>
                </li>
              ))}
            </ol>
          )}
        </div>
      )}
    </section>
  )
}

function preview(text: string): string {
  const flat = plainSnippet(text).replace(/\s+/g, ' ').trim()
  return flat.length > 240 ? `${flat.slice(0, 240)}…` : flat
}
