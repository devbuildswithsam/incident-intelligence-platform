import { Can } from '../../auth/Can'
import { useIndexStatus, useStartReembed } from '../../hooks/useKnowledge'
import { JobSteps } from '../JobSteps'

const REEMBED_STEP_LABELS: Record<string, string> = {
  prepare: 'Prepare the new configuration',
  documents: 'Re-embed the documents',
  incidents: 'Re-embed the incidents',
  switch: 'Switch searches to the new index',
}

/**
 * The search index (OPS-43): which embedding model searches use, and whether
 * the settings ask for a rebuild. "Rebuild index" queues the re-embedding job
 * after a confirmation; the old index keeps answering until the switch.
 */
export function IndexStatusPanel() {
  const status = useIndexStatus()
  const rebuild = useStartReembed()

  if (status.isPending) return <p role="status">Loading the index status…</p>
  if (status.isError) {
    return (
      <p role="alert" className="form-error">
        Could not load the index status: {status.error.message}
      </p>
    )
  }
  const { active, job } = status.data
  const running = job?.status === 'queued' || job?.status === 'running'

  const onRebuild = () => {
    const ok = window.confirm(
      'Rebuild the search index with the configured embedding settings? ' +
        'Every document and incident is embedded again; searches keep using the current index until it finishes.',
    )
    if (ok) rebuild.mutate()
  }

  return (
    <section className="panel index-status" aria-label="Search index">
      <h2>Search index</h2>
      <p>
        {active ? (
          <>
            Searches use{' '}
            <strong>
              {active.provider}/{active.model}
            </strong>{' '}
            ({active.dimension} dimensions, chunking {active.chunking_version}):{' '}
            {active.embedded_chunks.toLocaleString()} embedded passages.
          </>
        ) : (
          'Nothing is indexed yet.'
        )}
      </p>
      <p className={status.data.rebuild_needed ? 'warning' : 'muted'}>{status.data.message}</p>
      {job && (running || job.status === 'failed') && (
        <details open={running}>
          <summary>
            Latest re-embedding job #{job.id}: {job.status}
          </summary>
          <JobSteps steps={job.steps} labels={REEMBED_STEP_LABELS} label="Re-embedding steps" />
        </details>
      )}
      <Can permission="knowledge:manage">
        <button
          type="button"
          className="button--secondary"
          onClick={onRebuild}
          // Only when the settings changed: otherwise the backend refuses (409).
          disabled={running || !status.data.rebuild_needed || rebuild.isPending}
          title={status.data.rebuild_needed ? undefined : 'The index already uses the settings'}
        >
          {running ? 'Rebuilding…' : 'Rebuild index'}
        </button>
      </Can>
      {rebuild.isError && (
        <p role="alert" className="form-error">
          {rebuild.error.message}
        </p>
      )}
    </section>
  )
}
