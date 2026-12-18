import { zodResolver } from '@hookform/resolvers/zod'
import type { ReactNode } from 'react'
import { useForm } from 'react-hook-form'

import {
  incidentFormSchema,
  type IncidentFormField,
  type IncidentFormValues,
} from '../schemas/incidentForm'
import { ApiError } from '../services/api'
import { CATEGORIES, ENVIRONMENTS, PRIORITIES } from '../types/incident'

interface Props {
  mode: 'create' | 'edit'
  defaultValues: IncidentFormValues
  submitLabel: string
  /** Called with all values and the names of the fields the user changed. */
  onSubmit: (values: IncidentFormValues, changed: IncidentFormField[]) => Promise<void>
  onCancel: () => void
}

/**
 * The create/edit form. React Hook Form keeps track of the values, which fields
 * changed ("dirty") and the errors. Zod (via zodResolver) checks the rules on
 * submit, then again after every change once a field has an error.
 */
export function IncidentForm({ mode, defaultValues, submitLabel, onSubmit, onCancel }: Props) {
  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, dirtyFields, isSubmitting },
  } = useForm<IncidentFormValues>({
    resolver: zodResolver(incidentFormSchema),
    defaultValues,
  })

  const submit = handleSubmit(async (values) => {
    const changed = (Object.keys(dirtyFields) as IncidentFormField[]).filter(
      (field) => dirtyFields[field],
    )
    try {
      await onSubmit(values, changed)
    } catch (error) {
      // The backend's 422 errors go next to the matching field; anything
      // else is shown above the buttons.
      const fieldErrors = error instanceof ApiError ? error.fieldErrors : {}
      const known = Object.entries(fieldErrors).filter(([field]) => field in defaultValues)
      for (const [field, message] of known) {
        setError(field as IncidentFormField, { message })
      }
      if (known.length === 0) {
        setError('root.server', {
          message: error instanceof Error ? error.message : 'Saving failed',
        })
      }
    }
  })

  // One labelled field with its error message underneath. aria-invalid and
  // aria-describedby tell screen readers about the error.
  const field = (name: IncidentFormField, label: string, input: ReactNode) => (
    <div className="form-field">
      <label htmlFor={name}>{label}</label>
      {input}
      {errors[name] && (
        <p id={`${name}-error`} className="form-error" role="alert">
          {errors[name].message}
        </p>
      )}
    </div>
  )
  const a11y = (name: IncidentFormField) => ({
    id: name,
    'aria-invalid': errors[name] ? true : undefined,
    'aria-describedby': errors[name] ? `${name}-error` : undefined,
  })

  return (
    <form className="incident-form" onSubmit={(event) => void submit(event)} noValidate>
      {field('title', 'Title', <input type="text" {...a11y('title')} {...register('title')} />)}
      {field(
        'description',
        'Description',
        <textarea rows={5} {...a11y('description')} {...register('description')} />,
      )}

      <div className="form-row">
        {field(
          'priority',
          'Priority',
          <select {...a11y('priority')} {...register('priority')}>
            <option value="" disabled>
              Choose…
            </option>
            {PRIORITIES.map((p) => (
              <option key={p}>{p}</option>
            ))}
          </select>,
        )}
        {field(
          'category',
          'Category',
          <select {...a11y('category')} {...register('category')}>
            {CATEGORIES.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>,
        )}
        {field(
          'environment',
          'Environment',
          <select {...a11y('environment')} {...register('environment')}>
            {ENVIRONMENTS.map((e) => (
              <option key={e}>{e}</option>
            ))}
          </select>,
        )}
      </div>

      {field(
        'affected_system',
        'Affected system',
        <input type="text" {...a11y('affected_system')} {...register('affected_system')} />,
      )}

      <div className="form-row">
        {field(
          'started_at',
          'Started (your local time)',
          <input type="datetime-local" {...a11y('started_at')} {...register('started_at')} />,
        )}
        {field(
          'detected_at',
          'Detected (your local time)',
          <input type="datetime-local" {...a11y('detected_at')} {...register('detected_at')} />,
        )}
        {mode === 'edit' &&
          field(
            'resolved_at',
            'Resolved (your local time)',
            <input type="datetime-local" {...a11y('resolved_at')} {...register('resolved_at')} />,
          )}
      </div>

      {errors.root?.server && (
        <div role="alert" className="panel panel--error">
          {errors.root.server.message}
        </div>
      )}

      <div className="form-actions">
        <button type="submit" disabled={isSubmitting}>
          {isSubmitting ? 'Saving…' : submitLabel}
        </button>
        <button type="button" className="button--secondary" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  )
}
