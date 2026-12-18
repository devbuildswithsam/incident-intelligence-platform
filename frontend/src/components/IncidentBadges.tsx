import type { Priority, Status } from '../types/incident'

// Small coloured labels. The CSS class carries the colour, and the text is
// always shown too, so the meaning never depends on colour alone (accessibility).

export function PriorityBadge({ priority }: { priority: Priority }) {
  return <span className={`badge badge--${priority.toLowerCase()}`}>{priority}</span>
}

export function StatusBadge({ status }: { status: Status }) {
  // "In Progress" -> "in-progress"
  const modifier = status.toLowerCase().replace(' ', '-')
  return <span className={`badge badge--status badge--${modifier}`}>{status}</span>
}
