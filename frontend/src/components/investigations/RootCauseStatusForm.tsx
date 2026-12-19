import { useCan } from '../../auth/auth'
import { zodResolver } from '@hookform/resolvers/zod'
import { useForm, useWatch } from 'react-hook-form'

import { useChangeRootCauseStatus } from '../../hooks/useInvestigations'
import { rootCauseStatusSchema, type RootCauseStatusValues } from '../../schemas/investigationForms'
import { ApiError } from '../../services/api'
import {
  NOTE_REQUIRED,
  ROOT_CAUSE_STATUS_LABELS,
  ROOT_CAUSE_TRANSITIONS,
  type RootCause,
} from '../../types/investigation'

/**
 * An engineer moves a root cause to another status. Only the moves the
 * backend allows are offered; Confirmed and Rejected need a note.
 */
export function RootCauseStatusForm({ cause }: { cause: RootCause }) {
  // Only engineers decide a root cause's status (OPS-86); viewers see it, read-only.
  const canChange = useCan('rootcause:confirm')
  const change = useChangeRootCauseStatus(cause.incident_id)
  const options = ROOT_CAUSE_TRANSITIONS[cause.status]
  const {
    register,
    handleSubmit,
    setError,
    reset,
    control,
    formState: { errors, isSubmitting },
  } = useForm<RootCauseStatusValues>({
    resolver: zodResolver(rootCauseStatusSchema),
    defaultValues: { status: options[0], note: '' },
  })
  const status = useWatch({ control, name: 'status' })
  const prefix = `cause-${cause.id}`

  const submit = handleSubmit(async (values) => {
    try {
      const updated = await change.mutateAsync({
        id: cause.id,
        status: values.status,
        note: values.note.trim() || null,
      })
      const next = ROOT_CAUSE_TRANSITIONS[updated.status]
      reset({ status: next[0], note: '' })
    } catch (error) {
      const message = error instanceof Error ? error.message : 'Saving failed'
      const field = error instanceof ApiError && error.fieldErrors.note ? 'note' : 'root.server'
      setError(field, { message })
    }
  })

  if (!canChange) return null

  return (
    <form
      className="cause-status"
      aria-label={`Change the status of ${cause.title}`}
      onSubmit={(event) => void submit(event)}
      noValidate
    >
      <div className="form-field">
        <label htmlFor={`${prefix}-status`}>New status</label>
        <select id={`${prefix}-status`} {...register('status')}>
          {options.map((option) => (
            <option key={option} value={option}>
              {ROOT_CAUSE_STATUS_LABELS[option]}
            </option>
          ))}
        </select>
      </div>
      <div className="form-field">
        <label htmlFor={`${prefix}-note`}>
          Note{NOTE_REQUIRED.includes(status) ? ' (required: why?)' : ' (optional)'}
        </label>
        <textarea
          id={`${prefix}-note`}
          rows={2}
          aria-invalid={errors.note ? true : undefined}
          aria-describedby={errors.note ? `${prefix}-note-error` : undefined}
          {...register('note')}
        />
        {errors.note && (
          <p id={`${prefix}-note-error`} className="form-error" role="alert">
            {errors.note.message}
          </p>
        )}
      </div>
      {errors.root?.server && (
        <p role="alert" className="form-error">
          {errors.root.server.message}
        </p>
      )}
      <button type="submit" className="button--small" disabled={isSubmitting}>
        {isSubmitting ? 'Saving…' : 'Change status'}
      </button>
    </form>
  )
}
