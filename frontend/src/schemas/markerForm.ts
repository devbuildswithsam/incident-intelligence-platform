// Validation rules for the "add marker" form, mirroring MarkerCreate in
// backend/app/schemas/timeline_marker.py. The backend checks again.

import { z } from 'zod'

import { MARKER_KINDS, type MarkerCreate } from '../types/logs'
import { localInputToIso } from './incidentForm'

/** Same tolerance as the backend: clocks on different machines disagree a little. */
const FUTURE_TOLERANCE_MS = 5 * 60 * 1000

export const markerFormSchema = z.object({
  // The datetime-local input's text, in local time ("2026-10-02T08:35").
  time: z
    .string()
    .min(1, 'When did it happen?')
    .refine((value) => !Number.isNaN(new Date(value).getTime()), 'Not a valid time')
    .refine(
      (value) => new Date(value).getTime() <= Date.now() + FUTURE_TOLERANCE_MS,
      'Cannot be in the future',
    ),
  kind: z.enum(MARKER_KINDS),
  title: z
    .string()
    .trim()
    .min(3, 'Title must be at least 3 characters')
    .max(200, 'Title must be at most 200 characters'),
  details: z.string().max(2000, 'Details must be at most 2,000 characters'),
})

export type MarkerFormValues = z.input<typeof markerFormSchema>
export type MarkerFormField = keyof MarkerFormValues

export const EMPTY_MARKER: MarkerFormValues = {
  time: '',
  kind: 'deployment',
  title: '',
  details: '',
}

/** Form values -> the API body (local time -> UTC ISO, blank details -> null). */
export function toMarkerCreate(values: MarkerFormValues): MarkerCreate {
  return {
    time: localInputToIso(values.time) ?? '',
    kind: values.kind,
    title: values.title.trim(),
    details: values.details.trim() || null,
  }
}
