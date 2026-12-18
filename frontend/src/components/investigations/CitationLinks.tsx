import { Link } from 'react-router'

import { useErrorGroups, useLogFiles } from '../../hooks/useLogs'
import type { CitationItem, RetrievedItem } from '../../types/investigation'
import type { McpToolCall } from '../../types/mcp'
import {
  evidenceUrl,
  isDocumentEvidenceId,
  isIncidentEvidenceId,
  isToolEvidenceId,
  parseLogEvidenceId,
  parseMarkerEvidenceId,
} from '../../utils/evidence'

/**
 * The evidence IDs an item of the report cites, as links:
 * - a log line opens the log viewer at that line;
 * - an error group opens its first sample line;
 * - a marker opens the Timeline tab;
 * - a knowledge base passage (EV-DOC) opens the passage the model was shown;
 * - a similar past incident (EV-INC) opens that incident's page;
 * - an external tool result (EV-TOOL, OPS-71) opens what the tool answered.
 * IDs the citation check rejected are struck through, with the reason.
 */
export function CitationLinks(props: {
  incidentId: number
  ids: string[]
  check?: CitationItem
  /** The investigation's retrieved passages and incidents, by evidence ID (OPS-42). */
  references?: Map<string, RetrievedItem>
  onOpenReference?: (item: RetrievedItem) => void
  /** The investigation's external tool calls, by evidence ID (OPS-71). */
  toolCalls?: Map<string, McpToolCall>
  onOpenToolCall?: (call: McpToolCall) => void
}) {
  const files = useLogFiles(props.incidentId)
  const groups = useErrorGroups(props.incidentId)
  if (props.ids.length === 0) return null

  const invalid = new Map(props.check?.invalid.map((c) => [c.evidence_id, c.reason]) ?? [])
  const fileName = (fileId: number) =>
    files.data?.find((f) => f.id === fileId)?.original_name ?? `file ${fileId}`

  return (
    <span className="citations">
      {props.ids.map((id) => {
        const reason = invalid.get(id)
        if (reason) {
          return (
            <span key={id} className="citation citation--invalid" title={`Not valid: ${reason}`}>
              <s>{id}</s> <span className="muted">({reason})</span>
            </span>
          )
        }
        const reference = props.references?.get(id)
        if (reference && isDocumentEvidenceId(id)) {
          return (
            <button
              key={id}
              type="button"
              className="citation citation--reference"
              title={`${id}: open the passage`}
              onClick={() => props.onOpenReference?.(reference)}
            >
              {reference.title}
              {reference.where && ` · ${reference.where}`}
            </button>
          )
        }
        if (reference?.incident_id && isIncidentEvidenceId(id)) {
          return (
            <Link
              key={id}
              className="citation"
              to={`/incidents/${reference.incident_id}`}
              title={`${id}: ${reference.title}`}
            >
              {reference.external_ref ?? id}
            </Link>
          )
        }
        const toolCall = props.toolCalls?.get(id)
        if (toolCall && isToolEvidenceId(id)) {
          return (
            <button
              key={id}
              type="button"
              className="citation citation--reference"
              title={`${id}: open what ${toolCall.server} answered`}
              onClick={() => props.onOpenToolCall?.(toolCall)}
            >
              {toolCall.server} · {toolCall.tool}
            </button>
          )
        }
        const line = parseLogEvidenceId(id)
        if (line) {
          return (
            <Link key={id} className="citation" to={evidenceUrl(props.incidentId, id)} title={id}>
              {fileName(line.fileId)}:{line.lineNo}
            </Link>
          )
        }
        if (parseMarkerEvidenceId(id) !== null) {
          return (
            <Link
              key={id}
              className="citation"
              to={`/incidents/${props.incidentId}?tab=timeline`}
              title={id}
            >
              marker {id.slice('EV-MRK-'.length)}
            </Link>
          )
        }
        const group = groups.data?.find((g) => g.evidence_id === id)
        const sample = group?.sample_evidence_ids[0]
        if (group && sample) {
          return (
            <Link
              key={id}
              className="citation"
              to={evidenceUrl(props.incidentId, sample)}
              title={`${id}: ${group.template}`}
            >
              error group ({group.count.toLocaleString()}×)
            </Link>
          )
        }
        return (
          <span key={id} className="citation">
            {id}
          </span>
        )
      })}
    </span>
  )
}
