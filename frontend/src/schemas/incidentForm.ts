// Validation rules for the incident form, mirroring the backend schemas
// (backend/app/schemas/incident.py). The backend checks again. These rules
// exist so users see mistakes immediately, before anything is sent.

import { z } from 'zod'

import { CATEGORIES, ENVIRONMENTS, PRIORITIES, type Incident } from '../types/incident'

/** Same tolerance as the backend: clocks on different machines disagree a little. */
const FUTURE_TOLERANCE_MS = 5 * 60 * 1000

// --- Time conversion --------------------------------------------------------
// <input type="datetime-local"> works with local time without a zone, e.g.
// "2026-11-28T15:32". The API wants UTC with a zone, e.g. "2026-11-28T10:02:00.000Z".

/** "2026-11-28T15:32" (local) -> ISO in UTC, or null for an empty input. */
export function localInputToIso(value: string): string | null {
  return value ? new Date(value).toISOString() : null
}

/** ISO from the API -> "2026-11-28T15:32" in the browser's local time. */
export function isoToLocalInput(iso: string | null): string {
  if (!iso) return ''
  const date = new Date(iso)
  const pad = (n: number) => String(n).padStart(2, '0')
  return (
    `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}` +
    `T${pad(date.getHours())}:${pad(date.getMinutes())}`
  )
}

// --- The schema -------------------------------------------------------------

const TIME_FIELDS = ['started_at', 'detected_at', 'resolved_at'] as const

export const incidentFormSchema = z
  .object({
    title: z
      .string()
      .trim()
      .min(3, 'Title must be at least 3 characters')
      .max(200, 'Title must be at most 200 characters'),
    description: z.string().max(10_000, 'Description must be at most 10,000 characters'),
    priority: z.enum(PRIORITIES, { error: 'Choose a priority' }),
    category: z.enum(CATEGORIES),
    affected_system: z
      .string()
      .trim()
      .min(1, 'Affected system is required')
      .max(200, 'Affected system must be at most 200 characters'),
    environment: z.enum(ENVIRONMENTS),
    // Times stay as the input's text here ("" = not set) and are converted on submit.
    started_at: z.string(),
    detected_at: z.string(),
    resolved_at: z.string(),
  })
  .superRefine((values, ctx) => {
    const time = (field: (typeof TIME_FIELDS)[number]) =>
      values[field] ? new Date(values[field]).getTime() : null

    const latestAllowed = Date.now() + FUTURE_TOLERANCE_MS
    for (const field of TIME_FIELDS) {
      const value = time(field)
      if (value !== null && value > latestAllowed) {
        ctx.addIssue({ code: 'custom', path: [field], message: 'Cannot be in the future' })
      }
    }

    const started = time('started_at')
    if (started === null) return
    for (const field of ['detected_at', 'resolved_at'] as const) {
      const value = time(field)
      if (value !== null && value < started) {
        ctx.addIssue({ code: 'custom', path: [field], message: 'Cannot be before the start time' })
      }
    }
  })

/** What the form holds while the user types (z.input = before validation). */
export type IncidentFormValues = z.input<typeof incidentFormSchema>
export type IncidentFormField = keyof IncidentFormValues

/** Empty form for a new incident. Priority starts empty, so the user must choose. */
export const emptyIncidentForm: IncidentFormValues = {
  title: '',
  description: '',
  priority: '' as IncidentFormValues['priority'],
  category: 'other',
  affected_system: '',
  environment: 'production',
  started_at: '',
  detected_at: '',
  resolved_at: '',
}

/** Form values for editing an existing incident. */
export function incidentToForm(incident: Incident): IncidentFormValues {
  return {
    title: incident.title,
    description: incident.description,
    priority: incident.priority,
    category: incident.category,
    affected_system: incident.affected_system,
    environment: incident.environment,
    started_at: isoToLocalInput(incident.started_at),
    detected_at: isoToLocalInput(incident.detected_at),
    resolved_at: isoToLocalInput(incident.resolved_at),
  }
}

/** Convert one form field to the value the API expects. */
export function toApiValue(field: IncidentFormField, values: IncidentFormValues) {
  if ((TIME_FIELDS as readonly string[]).includes(field)) {
    return localInputToIso(values[field])
  }
  const value = values[field]
  return typeof value === 'string' ? value.trim() : value
}
