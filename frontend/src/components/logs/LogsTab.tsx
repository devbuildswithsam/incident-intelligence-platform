import { Can } from '../../auth/Can'
import { useSearchParams } from 'react-router'

import { useLogFiles } from '../../hooks/useLogs'
import type { LogFile } from '../../types/logs'
import { ErrorGroupsPanel } from './ErrorGroupsPanel'
import { IncidentTimeline } from '../timeline/IncidentTimeline'
import { LogEntryViewer } from './LogEntryViewer'
import { LogFileList } from './LogFileList'
import { LogUpload } from './LogUpload'
import { VIEW_KEYS, filtersToUrl, viewFromUrl } from './logsView'

/**
 * The incident's Logs tab: upload, files, the entry viewer, error groups and
 * the timeline. All view state is in the URL (see logsView.ts).
 */
export function LogsTab({ incidentId }: { incidentId: number }) {
  const [searchParams, setSearchParams] = useSearchParams()
  const view = viewFromUrl(searchParams)
  const files = useLogFiles(incidentId)

  /** Change some URL values; undefined removes one. */
  const updateUrl = (changes: Record<string, string | undefined>) => {
    setSearchParams((current) => {
      const next = new URLSearchParams(current)
      for (const [key, value] of Object.entries(changes)) {
        if (value) next.set(key, value)
        else next.delete(key)
      }
      return next
    })
  }

  /** Open an evidence line: its file, its page, highlighted. Filters are cleared,
   * so the line can't be hidden by them. */
  const openEvidence = (evidenceId: string) => {
    setSearchParams((current) => {
      const next = new URLSearchParams(current)
      for (const key of VIEW_KEYS) next.delete(key)
      next.set('tab', 'logs')
      next.set('ev', evidenceId)
      return next
    })
  }

  const selectFile = (file: LogFile) =>
    updateUrl({ file: String(file.id), ev: undefined, page: undefined })

  // Show the file from the URL; otherwise the first parsed one.
  const fileList = files.data ?? []
  const selected =
    view.fileId !== null
      ? (fileList.find((f) => f.id === view.fileId) ?? null)
      : (fileList.find((f) => f.status === 'parsed') ?? null)
  const fileNames = new Map(fileList.map((f) => [f.id, f.original_name]))

  return (
    <div className="logs">
      <div className="logs__files">
        <Can permission="incident:write">
          <LogUpload incidentId={incidentId} onUploaded={selectFile} />
        </Can>
        {files.isPending && <p role="status">Loading log files…</p>}
        {files.isError && (
          <div role="alert" className="panel panel--error">
            Could not load the log files: {files.error.message}
          </div>
        )}
        {files.isSuccess && (
          <LogFileList
            incidentId={incidentId}
            files={fileList}
            selectedId={selected?.id ?? null}
            onSelect={selectFile}
          />
        )}
      </div>

      {files.isSuccess && fileList.length > 0 && (
        <div className="logs__layout">
          <div className="logs__main">
            {view.fileId !== null && selected === null ? (
              <div role="alert" className="panel panel--error">
                Log file {view.fileId} is not part of this incident.
              </div>
            ) : selected?.status === 'uploaded' ? (
              <p role="status" className="muted">
                Parsing {selected.original_name}… Its entries appear here when it’s done.
              </p>
            ) : selected !== null ? (
              <LogEntryViewer
                key={selected.id}
                incidentId={incidentId}
                file={selected}
                view={view}
                onFiltersChange={(filters) =>
                  updateUrl({
                    ...filtersToUrl(filters),
                    file: String(selected.id),
                    ev: undefined,
                    page: undefined,
                  })
                }
                onPageChange={(page) =>
                  updateUrl({
                    page: page > 1 ? String(page) : undefined,
                    ev: undefined,
                    file: String(selected.id),
                  })
                }
              />
            ) : (
              <p className="muted">No parsed log file to show yet.</p>
            )}
          </div>
          <aside className="logs__side">
            <ErrorGroupsPanel incidentId={incidentId} onOpenEvidence={openEvidence} />
            <IncidentTimeline
              incidentId={incidentId}
              fileNames={fileNames}
              onOpenEvidence={openEvidence}
            />
          </aside>
        </div>
      )}
    </div>
  )
}
