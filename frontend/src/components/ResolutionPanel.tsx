import { Can } from '../auth/Can'
import { zodResolver } from '@hookform/resolvers/zod'
import { useState } from 'react'
import { useForm } from 'react-hook-form'

import { useResolution, useRootCauses, useSaveResolution } from '../hooks/useFeedback'
import { resolutionSchema, type ResolutionValues } from '../schemas/investigationForms'
import type { RootCause, ValidatedResolution } from '../types/investigation'
import { formatTime } from '../utils/format'

/**
 * What actually fixed the incident, written by an engineer, optionally linked
 * to a confirmed root cause. P4 uses these to find similar past incidents.
 */
export function ResolutionPanel({ incidentId }: { incidentId: number }) {
  const resolution = useResolution(incidentId)
  const causes = useRootCauses(incidentId)
  const [editing, setEditing] = useState(false)
  const confirmed = (causes.data ?? []).filter((c) => c.status === 'confirmed')

  return (
    <section aria-labelledby="resolution-heading" className="resolution">
      <h2 id="resolution-heading">Validated resolution</h2>
      {resolution.isPending && <p role="status">Loading the resolution…</p>}
      {resolution.isError && (
        <div role="alert" className="panel panel--error">
          Could not load the resolution: {resolution.error.message}
        </div>
      )}
      {resolution.isSuccess &&
        (editing ? (
          <ResolutionForm
            incidentId={incidentId}
            current={resolution.data}
            confirmed={confirmed}
            onDone={() => setEditing(false)}
          />
        ) : (
          <>
            {resolution.data ? (
              <ResolutionView resolution={resolution.data} causes={causes.data ?? []} />
            ) : (
              <p className="muted">No validated resolution yet.</p>
            )}
            <Can permission="incident:write">
              <button type="button" className="button--secondary" onClick={() => setEditing(true)}>
                {resolution.data ? 'Edit resolution' : 'Add resolution'}
              </button>
            </Can>
          </>
        ))}
    </section>
  )
}

function ResolutionView(props: { resolution: ValidatedResolution; causes: RootCause[] }) {
  const cause = props.causes.find((c) => c.id === props.resolution.root_cause_id)
  return (
    <>
      <p className="description">{props.resolution.text}</p>
      {cause && <p>Fixed root cause: {cause.title}</p>}
      <p className="muted">
        By {props.resolution.updated_by}, {formatTime(props.resolution.updated_at)}
      </p>
    </>
  )
}

function ResolutionForm(props: {
  incidentId: number
  current: ValidatedResolution | null
  confirmed: RootCause[]
  onDone: () => void
}) {
  const save = useSaveResolution(props.incidentId)
  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<ResolutionValues>({
    resolver: zodResolver(resolutionSchema),
    defaultValues: {
      text: props.current?.text ?? '',
      rootCauseId: props.current?.root_cause_id ? String(props.current.root_cause_id) : '',
    },
  })

  const submit = handleSubmit(async (values) => {
    try {
      await save.mutateAsync({
        text: values.text.trim(),
        root_cause_id: values.rootCauseId ? Number(values.rootCauseId) : null,
      })
      props.onDone()
    } catch (error) {
      setError('root.server', { message: error instanceof Error ? error.message : 'Saving failed' })
    }
  })

  return (
    <form aria-label="Validated resolution" onSubmit={(event) => void submit(event)} noValidate>
      <div className="form-field">
        <label htmlFor="resolution-text">What fixed it?</label>
        <textarea
          id="resolution-text"
          rows={4}
          aria-invalid={errors.text ? true : undefined}
          aria-describedby={errors.text ? 'resolution-text-error' : undefined}
          {...register('text')}
        />
        {errors.text && (
          <p id="resolution-text-error" className="form-error" role="alert">
            {errors.text.message}
          </p>
        )}
      </div>
      <div className="form-field">
        <label htmlFor="resolution-cause">Confirmed root cause (optional)</label>
        <select id="resolution-cause" {...register('rootCauseId')}>
          <option value="">— none —</option>
          {props.confirmed.map((cause) => (
            <option key={cause.id} value={String(cause.id)}>
              {cause.title}
            </option>
          ))}
        </select>
        {props.confirmed.length === 0 && (
          <p className="muted">Confirm a root cause in the Investigations tab to link it.</p>
        )}
      </div>
      {errors.root?.server && (
        <div role="alert" className="panel panel--error">
          {errors.root.server.message}
        </div>
      )}
      <div className="form-actions">
        <button type="submit" disabled={isSubmitting}>
          {isSubmitting ? 'Saving…' : 'Save resolution'}
        </button>
        <button type="button" className="button--secondary" onClick={props.onDone}>
          Cancel
        </button>
      </div>
    </form>
  )
}
