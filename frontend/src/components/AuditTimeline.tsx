import type { AuditEvent } from '../types/incident'
import {
  ACTION_TYPE_LABELS,
  RATING_LABELS,
  ROOT_CAUSE_STATUS_LABELS,
  type ActionType,
  type Rating,
  type RootCauseStatus,
} from '../types/investigation'
import { MARKER_KIND_LABELS, type MarkerKind } from '../types/logs'
import { formatTime } from '../utils/format'
import { formatBytes } from './logs/logFiles'

const ACTION_LABELS: Record<string, string> = {
  'incident.created': 'Created the incident',
  'incident.updated': 'Updated the incident',
  'incident.status_changed': 'Changed the status',
  'incident.trigger_updated': 'The alert changed state',
}

// The investigation's question about gaps in the evidence (OPS-64).
const ANSWER_LABELS: Record<string, string> = {
  uploaded: 'Uploaded more evidence: check it again',
  continue: 'Continue without the missing evidence',
}

const FIELD_LABELS: Record<string, string> = {
  title: 'Title',
  description: 'Description',
  priority: 'Priority',
  status: 'Status',
  category: 'Category',
  affected_system: 'Affected system',
  environment: 'Environment',
  started_at: 'Started',
  detected_at: 'Detected',
  resolved_at: 'Resolved',
  trigger_source: 'Opened by',
  trigger_key: 'Alert',
  trigger_state: 'Alert state',
  trigger_seen_at: 'Last alert notice',
}

const TIME_FIELDS = new Set(['started_at', 'detected_at', 'resolved_at', 'trigger_seen_at'])

function formatValue(field: string, value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (TIME_FIELDS.has(field) && typeof value === 'string') return formatTime(value)
  return String(value)
}

/**
 * History of one incident, oldest first: who did what, when, and what changed.
 * Besides the incident's own changes it shows its log files (uploaded, parsed)
 * and markers (added, deleted), which are audited as their own records.
 */
export function AuditTimeline({ events }: { events: AuditEvent[] }) {
  if (events.length === 0) return <p className="muted">No history yet.</p>

  // Parse events don't store the file name; the file's upload event does.
  const fileNames = new Map(
    events
      .filter((event) => event.action === 'log_file.uploaded')
      .map((event) => [event.entity_id, text(event.after?.original_name)]),
  )

  return (
    <ol className="timeline" aria-label="Audit history">
      {events.map((event) => {
        const related = describeRelated(event, fileNames)
        return (
          <li key={event.id} className="timeline__item">
            <div className="timeline__head">
              <strong>{related?.label ?? ACTION_LABELS[event.action] ?? event.action}</strong>
              <span className="muted">
                {' '}
                by {event.actor} ·{' '}
                <time dateTime={event.occurred_at}>{formatTime(event.occurred_at)}</time>
              </span>
            </div>
            {related ? (
              related.summary && <p className="timeline__summary muted">{related.summary}</p>
            ) : (
              <Changes event={event} />
            )}
            {event.note && <p className="timeline__note">“{event.note}”</p>}
          </li>
        )
      })}
    </ol>
  )
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

/** A label and a short summary for related records' events; null for the incident's own. */
function describeRelated(
  event: AuditEvent,
  fileNames: Map<string, string>,
): { label: string; summary?: string } | null {
  const file = fileNames.get(event.entity_id) || `log file ${event.entity_id}`
  const after = event.after ?? {}
  switch (event.action) {
    case 'log_file.uploaded':
      return {
        label: `Uploaded ${file}`,
        summary: typeof after.size_bytes === 'number' ? formatBytes(after.size_bytes) : undefined,
      }
    case 'log_file.parsed': {
      const count = typeof after.entry_count === 'number' ? after.entry_count : 0
      const format = text(after.format)
      return {
        label: `Parsed ${file}`,
        summary: `${count.toLocaleString()} ${count === 1 ? 'entry' : 'entries'}${format ? ` · format: ${format}` : ''}`,
      }
    }
    case 'log_file.parse_failed':
      return { label: `Could not parse ${file}`, summary: 'The file is kept; see the Logs tab.' }
    case 'timeline_marker.created':
    case 'timeline_marker.deleted': {
      // Created: the values are in `after`. Deleted: what it said is in `before`.
      const marker = event.action === 'timeline_marker.created' ? after : (event.before ?? {})
      const verb = event.action === 'timeline_marker.created' ? 'Added' : 'Deleted'
      const kind = MARKER_KIND_LABELS[text(marker.kind) as MarkerKind] ?? text(marker.kind)
      const time = text(marker.time)
      return {
        label: `${verb} marker: ${text(marker.title)}`,
        summary: [kind, time && `at ${formatTime(time)}`, `EV-MRK-${event.entity_id}`]
          .filter(Boolean)
          .join(' · '),
      }
    }
    case 'investigation.started':
      return {
        label: `Started AI investigation #${event.entity_id}`,
        summary: `prompt ${text(after.prompt_version)}`,
      }
    case 'investigation.answered':
      return {
        label: `Answered AI investigation #${event.entity_id}'s question`,
        summary: ANSWER_LABELS[text(after.answer)] ?? text(after.answer),
      }
    case 'root_cause.created':
      return {
        label: `AI suggested a cause: ${text(after.title)}`,
        summary: 'Status: Suspected',
      }
    case 'root_cause.status_changed': {
      const before = event.before ?? {}
      return {
        label: `Root cause #${event.entity_id}: ${causeStatus(before.status)} → ${causeStatus(after.status)}`,
      }
    }
    case 'pending_action.drafted':
    case 'pending_action.edited':
    case 'pending_action.approved':
    case 'pending_action.rejected':
    case 'pending_action.executed':
    case 'pending_action.failed': {
      const verb = ACTION_VERBS[event.action.split('.')[1]]
      const kind = ACTION_TYPE_LABELS[text(after.type) as ActionType] ?? 'action'
      const ref =
        after.result && typeof after.result === 'object'
          ? (after.result as Record<string, unknown>).external_ref
          : undefined
      return {
        label: `${verb} ${kind.toLowerCase()} #${event.entity_id}`,
        summary: typeof ref === 'string' ? ref : undefined,
      }
    }
    case 'report_feedback.created':
      return {
        label: `Rated an AI report: ${RATING_LABELS[text(after.rating) as Rating] ?? text(after.rating)}`,
        summary: [text(after.prompt_version), text(after.comment) && `“${text(after.comment)}”`]
          .filter(Boolean)
          .join(' · '),
      }
    case 'validated_resolution.saved':
      return {
        label: event.before ? 'Updated the validated resolution' : 'Added the validated resolution',
        summary: text(after.text),
      }
    default:
      return null
  }
}

const ACTION_VERBS: Record<string, string> = {
  drafted: 'Drafted',
  edited: 'Edited',
  approved: 'Approved',
  rejected: 'Rejected',
  executed: 'Sent',
  failed: 'Failed to send',
}

function causeStatus(value: unknown): string {
  return ROOT_CAUSE_STATUS_LABELS[text(value) as RootCauseStatus] ?? text(value)
}

function Changes({ event }: { event: AuditEvent }) {
  // Created: only "after" exists, so show the main starting values.
  if (event.before === null) {
    const after = event.after ?? {}
    const shown = ['priority', 'status', 'environment'].filter((field) => field in after)
    if (shown.length === 0) return null
    return (
      <p className="timeline__summary muted">
        {shown
          .map((field) => `${FIELD_LABELS[field]}: ${formatValue(field, after[field])}`)
          .join(' · ')}
      </p>
    )
  }

  // Updated: one row per changed field, before → after.
  const fields = Object.keys({ ...event.before, ...event.after })
  return (
    <table className="changes">
      <tbody>
        {fields.map((field) => (
          <tr key={field}>
            <th scope="row">{FIELD_LABELS[field] ?? field}</th>
            <td className="changes__before">{formatValue(field, event.before?.[field])}</td>
            <td aria-hidden="true">→</td>
            <td className="changes__after">{formatValue(field, event.after?.[field])}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}
