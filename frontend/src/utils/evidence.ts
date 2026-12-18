// Evidence IDs (see backend/app/evidence/ids.py). The UI reads these kinds:
// EV-LOG-<file>:<line> names one line of one uploaded file, EV-MRK-<id> a
// timeline marker an engineer added, EV-DOC-<doc>#c<n> a knowledge base passage
// and EV-INC-<number> a similar past incident (OPS-42).

export interface LogLineRef {
  fileId: number
  lineNo: number
}

// Same rule as the backend: whole numbers without leading zeros.
const LOG_ID = /^EV-LOG-([1-9]\d{0,9}):([1-9]\d{0,9})$/
const MAX_INT = 2_147_483_647

/** "EV-LOG-12:47" -> { fileId: 12, lineNo: 47 }; anything else -> null. */
export function parseLogEvidenceId(text: string | null | undefined): LogLineRef | null {
  const match = LOG_ID.exec(text?.trim() ?? '')
  if (!match) return null
  const fileId = Number(match[1])
  const lineNo = Number(match[2])
  return fileId <= MAX_INT && lineNo <= MAX_INT ? { fileId, lineNo } : null
}

export function isLogEvidenceId(text: string): boolean {
  return parseLogEvidenceId(text) !== null
}

const MARKER_ID = /^EV-MRK-([1-9]\d{0,9})$/

/** "EV-MRK-5" -> 5 (the timeline marker's id); anything else -> null. */
export function parseMarkerEvidenceId(text: string | null | undefined): number | null {
  const match = MARKER_ID.exec(text?.trim() ?? '')
  const id = match ? Number(match[1]) : null
  return id !== null && id <= MAX_INT ? id : null
}

/**
 * The address that opens an evidence line in the log viewer, e.g.
 * /incidents/7?tab=logs&ev=EV-LOG-12:47. P3 reports link to evidence this way.
 */
export function evidenceUrl(incidentId: number, evidenceId: string): string {
  const query = new URLSearchParams({ tab: 'logs', ev: evidenceId })
  return `/incidents/${incidentId}?${query.toString()}`
}

const DOC_ID = /^EV-DOC-([1-9]\d{0,9})#c(0|[1-9]\d{0,9})$/

export function isDocumentEvidenceId(text: string): boolean {
  return DOC_ID.test(text.trim())
}

const INCIDENT_ID = /^EV-INC-([1-9]\d{0,9})$/

export function isIncidentEvidenceId(text: string): boolean {
  return INCIDENT_ID.test(text.trim())
}

const TOOL_ID = /^EV-TOOL-([1-9]\d{0,9})$/

/** EV-TOOL-<id>: what an external MCP tool answered (OPS-71). */
export function isToolEvidenceId(text: string): boolean {
  return TOOL_ID.test(text.trim())
}
