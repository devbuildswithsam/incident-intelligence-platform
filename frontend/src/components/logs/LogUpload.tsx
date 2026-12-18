import { useRef, useState, type FormEvent } from 'react'

import { useLogFiles, useUploadLogFile } from '../../hooks/useLogs'
import { LOG_EXTENSIONS, type LogFile } from '../../types/logs'
import { checkLogFile } from './logFiles'

/**
 * Choose a log file and upload it, with a progress bar. Simple checks
 * (extension, empty file) happen here at once; the backend checks the rest
 * (size limit, duplicates, binary content) and its message is shown as is.
 */
export function LogUpload(props: { incidentId: number; onUploaded: (file: LogFile) => void }) {
  const upload = useUploadLogFile(props.incidentId)
  const files = useLogFiles(props.incidentId)
  const [file, setFile] = useState<File | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [result, setResult] = useState<LogFile | null>(null)
  const input = useRef<HTMLInputElement>(null)

  const onChoose = (chosen: File | null) => {
    setFile(chosen)
    setResult(null)
    upload.reset()
    setProblem(chosen ? checkLogFile(chosen) : null)
  }

  const onSubmit = (event: FormEvent) => {
    event.preventDefault()
    if (!file || problem) return
    upload.mutate(file, {
      onSuccess: (uploaded) => {
        setResult(uploaded)
        setFile(null)
        if (input.current) input.current.value = '' // ready for the next file
        props.onUploaded(uploaded)
      },
    })
  }

  return (
    <form className="log-upload" onSubmit={onSubmit}>
      <label htmlFor="log-file">Upload a log file</label>
      <input
        id="log-file"
        ref={input}
        type="file"
        accept={LOG_EXTENSIONS.join(',')}
        onChange={(event) => onChoose(event.target.files?.[0] ?? null)}
        aria-describedby="log-file-help"
      />
      <button type="submit" disabled={!file || Boolean(problem) || upload.isPending}>
        {upload.isPending ? 'Uploading…' : 'Upload'}
      </button>
      <p id="log-file-help" className="muted log-upload__help">
        {LOG_EXTENSIONS.join(', ')} · JSON lines, text, syslog or plain lines
      </p>

      {upload.isPending && (
        <progress
          className="log-upload__progress"
          max={1}
          value={upload.progress}
          aria-label="Upload progress"
        >
          {Math.round(upload.progress * 100)}%
        </progress>
      )}
      {problem && (
        <p role="alert" className="form-error">
          {problem}
        </p>
      )}
      {upload.isError && (
        <p role="alert" className="form-error">
          Upload failed: {upload.error.message}
        </p>
      )}
      {result && (
        // The latest state from the file list: it changes when parsing finishes.
        <UploadResult file={files.data?.find((f) => f.id === result.id) ?? result} />
      )}
    </form>
  )
}

function UploadResult({ file }: { file: LogFile }) {
  if (file.status === 'uploaded') {
    return (
      <p role="status" className="log-upload__done">
        Uploaded {file.original_name}. Parsing it in the background…
      </p>
    )
  }
  if (file.status === 'failed') {
    return (
      <p role="alert" className="form-error">
        Uploaded {file.original_name}, but it could not be parsed: {file.parse_error}
      </p>
    )
  }
  return (
    <p role="status" className="log-upload__done">
      Uploaded {file.original_name}: {file.format} format, {file.entry_count ?? 0} entries.
    </p>
  )
}
