// Helpers for uploaded log files (kept out of the component files, so React's
// fast refresh keeps working: a component file should only export components).

import { LOG_EXTENSIONS } from '../../types/logs'

/** A message for a file we already know the backend will refuse, or null. */
export function checkLogFile(file: File): string | null {
  const name = file.name.toLowerCase()
  if (!LOG_EXTENSIONS.some((extension) => name.endsWith(extension))) {
    return `"${file.name}" is not a log file. Allowed: ${LOG_EXTENSIONS.join(', ')}.`
  }
  if (file.size === 0) return `"${file.name}" is empty.`
  return null
}

/** "2.4 MB", "830 KB", "120 B". */
export function formatBytes(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`
  return `${bytes} B`
}
