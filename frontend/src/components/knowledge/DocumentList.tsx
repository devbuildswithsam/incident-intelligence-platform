import { useDocuments } from '../../hooks/useKnowledge'
import {
  DOCUMENT_CATEGORY_LABELS,
  type DocumentListItem,
  type DocumentStatus,
} from '../../types/knowledge'
import { formatTime } from '../../utils/format'

const STATUS_LABELS: Record<DocumentStatus, string> = {
  uploaded: 'Waiting',
  processing: 'Processing…',
  ready: 'Ready',
  failed: 'Failed',
}

/**
 * The knowledge base documents, newest first: status, embedded chunks and the
 * embedding model that made their vectors. Clicking a title opens its details.
 */
export function DocumentList(props: { selectedId: number | null; onSelect: (id: number) => void }) {
  const documents = useDocuments()

  if (documents.isPending) return <p role="status">Loading documents…</p>
  if (documents.isError) {
    return (
      <div role="alert" className="panel panel--error">
        Could not load the documents: {documents.error.message}{' '}
        <button type="button" onClick={() => void documents.refetch()}>
          Retry
        </button>
      </div>
    )
  }
  if (documents.data.length === 0) {
    return <p className="muted">No documents yet. Upload an SOP or a past RCA to start.</p>
  }

  return (
    <div className="table-wrap">
      <table className="table">
        <caption className="visually-hidden">Knowledge base documents</caption>
        <thead>
          <tr>
            <th scope="col">Title</th>
            <th scope="col">Category</th>
            <th scope="col">Status</th>
            <th scope="col">Chunks</th>
            <th scope="col">Embedding model</th>
            <th scope="col">Uploaded</th>
          </tr>
        </thead>
        <tbody>
          {documents.data.map((document) => (
            <tr
              key={document.id}
              className={document.id === props.selectedId ? 'row--selected' : ''}
            >
              <td>
                <button
                  type="button"
                  className="link-button"
                  aria-pressed={document.id === props.selectedId}
                  onClick={() => props.onSelect(document.id)}
                >
                  {document.title}
                </button>
                <div className="muted">{document.original_name}</div>
              </td>
              <td>{DOCUMENT_CATEGORY_LABELS[document.category]}</td>
              <td>
                <DocumentStatusBadge status={document.status} />
              </td>
              <td>{chunkText(document)}</td>
              <td>
                {document.embedding_model ? (
                  <>
                    {document.embedding_model.provider}/{document.embedding_model.model}{' '}
                    <span className="muted">({document.embedding_model.dimension} dims)</span>
                  </>
                ) : (
                  <span className="muted">—</span>
                )}
              </td>
              <td>{formatTime(document.uploaded_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function DocumentStatusBadge({ status }: { status: DocumentStatus }) {
  const tone = status === 'ready' ? 'badge--ok' : status === 'failed' ? 'badge--bad' : ''
  return <span className={`badge ${tone}`}>{STATUS_LABELS[status]}</span>
}

function chunkText(document: DocumentListItem): string {
  if (document.chunk_count === 0) return '—'
  if (document.embedded_chunk_count === document.chunk_count) return String(document.chunk_count)
  return `${document.embedded_chunk_count} of ${document.chunk_count} embedded`
}
