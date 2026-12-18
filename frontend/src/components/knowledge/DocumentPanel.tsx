import { isIngesting, useDocument, useDocumentChunks } from '../../hooks/useKnowledge'
import { DOCUMENT_CATEGORY_LABELS } from '../../types/knowledge'
import { formatTime } from '../../utils/format'
import { JobSteps } from '../JobSteps'
import { formatBytes } from '../logs/logFiles'
import { DocumentStatusBadge } from './DocumentList'

const INGEST_STEP_LABELS: Record<string, string> = {
  extract: 'Extract the text',
  redact: 'Redact secrets and personal data',
  chunk: 'Cut it into passages',
  embed: 'Embed the passages',
  finish: 'Finish',
}

/**
 * One document: its ingestion progress (loaded again every second while it
 * runs), what redaction replaced, and the embedding configuration of its chunks.
 */
export function DocumentPanel(props: { documentId: number; onClose: () => void }) {
  const document = useDocument(props.documentId)
  const ready = document.data?.status === 'ready'
  const chunks = useDocumentChunks(props.documentId, ready)

  return (
    <section className="panel document-panel" aria-label="Document details">
      <div className="reference-panel__head">
        <h2>{document.data?.title ?? 'Document'}</h2>
        <button type="button" className="button--secondary" onClick={props.onClose}>
          Close
        </button>
      </div>
      {document.isPending && <p role="status">Loading the document…</p>}
      {document.isError && (
        <p role="alert" className="form-error">
          Could not load the document: {document.error.message}
        </p>
      )}
      {document.data && (
        <>
          <p>
            <DocumentStatusBadge status={document.data.status} />{' '}
            <span className="muted">
              {DOCUMENT_CATEGORY_LABELS[document.data.category]} · {document.data.original_name} ·{' '}
              {formatBytes(document.data.size_bytes)} · uploaded{' '}
              {formatTime(document.data.uploaded_at)}
            </span>
          </p>
          {isIngesting(document.data.status) && (
            <p role="status">Ingesting in the background… this page updates by itself.</p>
          )}
          {document.data.error && (
            <p role="alert" className="form-error">
              {document.data.error}
            </p>
          )}
          {document.data.job && (
            <JobSteps
              steps={document.data.job.steps}
              labels={INGEST_STEP_LABELS}
              label="Ingestion steps"
            />
          )}
          <dl className="fields">
            <dt>Pages</dt>
            <dd>{document.data.page_count ?? '—'}</dd>
            <dt>Passages (chunks)</dt>
            <dd>
              {document.data.embedded_chunk_count} of {document.data.chunk_count} embedded
            </dd>
            <dt>Redacted</dt>
            <dd>{redactionText(document.data.redaction_counts)}</dd>
            {chunks.data?.embedding_config && (
              <>
                <dt>Embedding model</dt>
                <dd>
                  {chunks.data.embedding_config.provider}/{chunks.data.embedding_config.model}{' '}
                  (version {chunks.data.embedding_config.model_version},{' '}
                  {chunks.data.embedding_config.dimension} dimensions)
                </dd>
                <dt>Chunking</dt>
                <dd>{chunks.data.embedding_config.chunking_version}</dd>
              </>
            )}
          </dl>
        </>
      )}
    </section>
  )
}

function redactionText(counts: Record<string, number> | null): string {
  const entries = Object.entries(counts ?? {}).filter(([, count]) => count > 0)
  if (entries.length === 0) return 'Nothing'
  return entries.map(([kind, count]) => `${count} ${kind}`).join(', ')
}
