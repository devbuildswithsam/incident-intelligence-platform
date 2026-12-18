import { logFileDownloadUrl } from '../../services/api'
import type { LogFile } from '../../types/logs'
import { formatTime } from '../../utils/format'
import { formatBytes } from './logFiles'

/** The incident's uploaded files. "View" shows a file in the entry viewer. */
export function LogFileList(props: {
  incidentId: number
  files: LogFile[]
  selectedId: number | null
  onSelect: (file: LogFile) => void
}) {
  if (props.files.length === 0) {
    return (
      <div className="empty">
        <p>No log files yet. Upload one to see its entries, error groups and timeline.</p>
      </div>
    )
  }
  return (
    <div className="table-wrap">
      <table className="table" aria-label="Log files">
        <thead>
          <tr>
            <th scope="col">File</th>
            <th scope="col">Format</th>
            <th scope="col">Entries</th>
            <th scope="col">Size</th>
            <th scope="col">Uploaded</th>
            <th scope="col">
              <span className="visually-hidden">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {props.files.map((file) => {
            const selected = file.id === props.selectedId
            return (
              <tr key={file.id} className={selected ? 'row--selected' : undefined}>
                <td>
                  <strong>{file.original_name}</strong>
                  {file.status === 'uploaded' && <p className="muted">Parsing…</p>}
                  {file.status === 'failed' && (
                    <p className="form-error">Could not be parsed: {file.parse_error}</p>
                  )}
                </td>
                <td>{file.format ?? '—'}</td>
                <td>{file.entry_count?.toLocaleString() ?? '—'}</td>
                <td className="nowrap">{formatBytes(file.size_bytes)}</td>
                <td className="nowrap muted">{formatTime(file.uploaded_at)}</td>
                <td className="nowrap actions">
                  {file.status === 'parsed' && (
                    <button
                      type="button"
                      className="button--secondary"
                      aria-pressed={selected}
                      aria-label={`View ${file.original_name}`}
                      onClick={() => props.onSelect(file)}
                    >
                      {selected ? 'Viewing' : 'View'}
                    </button>
                  )}
                  <a
                    href={logFileDownloadUrl(props.incidentId, file.id)}
                    download={file.original_name}
                    aria-label={`Download ${file.original_name}`}
                  >
                    Download
                  </a>
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
