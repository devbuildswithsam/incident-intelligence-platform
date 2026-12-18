import { zodResolver } from '@hookform/resolvers/zod'
import type { ReactNode } from 'react'
import { useForm } from 'react-hook-form'

import { useCreateMarker } from '../../hooks/useMarkers'
import {
  EMPTY_MARKER,
  markerFormSchema,
  toMarkerCreate,
  type MarkerFormField,
  type MarkerFormValues,
} from '../../schemas/markerForm'
import { ApiError } from '../../services/api'
import { MARKER_KINDS, MARKER_KIND_LABELS, type TimelineMarker } from '../../types/logs'

/**
 * Add a change to the incident's timeline: a deployment, a config change or
 * something else that may not be in any log. Same pattern as the incident
 * form: React Hook Form holds the values, Zod checks them, and the backend's
 * 422 messages go next to the matching field.
 */
export function MarkerForm(props: {
  incidentId: number
  onAdded: (marker: TimelineMarker) => void
  onCancel: () => void
}) {
  const create = useCreateMarker(props.incidentId)
  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<MarkerFormValues>({
    resolver: zodResolver(markerFormSchema),
    defaultValues: EMPTY_MARKER,
  })

  const submit = handleSubmit(async (values) => {
    try {
      props.onAdded(await create.mutateAsync(toMarkerCreate(values)))
    } catch (error) {
      const fieldErrors = error instanceof ApiError ? error.fieldErrors : {}
      const known = Object.entries(fieldErrors).filter(([field]) => field in EMPTY_MARKER)
      for (const [field, message] of known) setError(field as MarkerFormField, { message })
      if (known.length === 0) {
        setError('root.server', {
          message: error instanceof Error ? error.message : 'Saving failed',
        })
      }
    }
  })

  const field = (name: MarkerFormField, label: string, input: ReactNode) => (
    <div className="form-field">
      <label htmlFor={`marker-${name}`}>{label}</label>
      {input}
      {errors[name] && (
        <p id={`marker-${name}-error`} className="form-error" role="alert">
          {errors[name].message}
        </p>
      )}
    </div>
  )
  const a11y = (name: MarkerFormField) => ({
    id: `marker-${name}`,
    'aria-invalid': errors[name] ? true : undefined,
    'aria-describedby': errors[name] ? `marker-${name}-error` : undefined,
  })

  return (
    <form
      className="incident-form marker-form"
      aria-label="Add a marker"
      onSubmit={(event) => void submit(event)}
      noValidate
    >
      <div className="form-row">
        {field(
          'time',
          'When (your local time)',
          <input type="datetime-local" {...a11y('time')} {...register('time')} />,
        )}
        {field(
          'kind',
          'Kind',
          <select {...a11y('kind')} {...register('kind')}>
            {MARKER_KINDS.map((kind) => (
              <option key={kind} value={kind}>
                {MARKER_KIND_LABELS[kind]}
              </option>
            ))}
          </select>,
        )}
      </div>
      {field(
        'title',
        'What changed',
        <input
          type="text"
          placeholder="e.g. Deployed checkout v2.14"
          {...a11y('title')}
          {...register('title')}
        />,
      )}
      {field(
        'details',
        'Details (optional)',
        <textarea rows={3} {...a11y('details')} {...register('details')} />,
      )}

      {errors.root?.server && (
        <div role="alert" className="panel panel--error">
          {errors.root.server.message}
        </div>
      )}

      <div className="form-actions">
        <button type="submit" disabled={isSubmitting}>
          {isSubmitting ? 'Saving…' : 'Add marker'}
        </button>
        <button type="button" className="button--secondary" onClick={props.onCancel}>
          Cancel
        </button>
      </div>
    </form>
  )
}
