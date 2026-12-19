import { Can } from '../../auth/Can'
import { zodResolver } from '@hookform/resolvers/zod'
import { useState } from 'react'
import { useForm } from 'react-hook-form'

import { useActions, useDecideAction, useDraftActions } from '../../hooks/useInvestigations'
import { useEditAction } from '../../hooks/useInvestigations'
import {
  jiraDefectSchema,
  workNoteSchema,
  type JiraDefectValues,
  type WorkNoteValues,
} from '../../schemas/investigationForms'
import {
  ACTION_TYPE_LABELS,
  type ActionStatus,
  type PendingAction,
} from '../../types/investigation'
import { formatTime } from '../../utils/format'
import {
  McpToolDraftForm,
  McpToolEditForm,
  McpToolPayloadView,
  McpToolResult,
} from './McpToolAction'

const STATUS_LABELS: Record<ActionStatus, string> = {
  draft: 'Draft',
  approved: 'Approved',
  rejected: 'Rejected',
  executed: 'Executed',
  failed: 'Failed',
}

/**
 * Drafted writes to other systems (a work note, a Jira defect, an external
 * MCP write tool). Nothing is sent until a lead approves it; then "Send"
 * runs it through its executor.
 */
export function ActionsPanel(props: { incidentId: number; investigationId: number | null }) {
  const actions = useActions(props.incidentId)
  const draft = useDraftActions(props.incidentId)
  const [draftingTool, setDraftingTool] = useState(false)

  return (
    <section aria-labelledby="actions-heading" className="actions-panel">
      <h3 id="actions-heading">Actions (need approval)</h3>
      <p className="muted">Drafts for other systems. Nothing is sent until a lead approves it.</p>
      <Can permission="action:create">
        <p className="form-actions">
          {props.investigationId !== null && (
            <button
              type="button"
              className="button--secondary"
              disabled={draft.isPending}
              onClick={() => props.investigationId && draft.mutate(props.investigationId)}
            >
              {draft.isPending ? 'Drafting…' : 'Draft a work note and a defect'}
            </button>
          )}
          {!draftingTool && (
            <button
              type="button"
              className="button--secondary"
              onClick={() => setDraftingTool(true)}
            >
              Draft an external tool action
            </button>
          )}
        </p>
      </Can>
      {draftingTool && (
        <McpToolDraftForm incidentId={props.incidentId} onDone={() => setDraftingTool(false)} />
      )}
      {draft.isError && (
        <p role="alert" className="form-error">
          {draft.error.message}
        </p>
      )}
      {actions.isPending && <p role="status">Loading actions…</p>}
      {actions.isError && (
        <div role="alert" className="panel panel--error">
          Could not load the actions: {actions.error.message}
        </div>
      )}
      {actions.isSuccess && actions.data.length === 0 && <p className="muted">No actions yet.</p>}
      {actions.isSuccess && actions.data.length > 0 && (
        <ul className="action-list">
          {actions.data.map((action) => (
            <ActionItem key={action.id} action={action} />
          ))}
        </ul>
      )}
    </section>
  )
}

function ActionItem({ action }: { action: PendingAction }) {
  const decide = useDecideAction(action.incident_id)
  const [editing, setEditing] = useState(false)
  const [rejecting, setRejecting] = useState(false)
  const [note, setNote] = useState('')
  const label = `${ACTION_TYPE_LABELS[action.type]} #${action.id}`
  const busy = decide.isPending

  return (
    <li className="action" aria-label={label}>
      <p>
        <strong>{label}</strong>{' '}
        <span className={`badge badge--action-${action.status}`}>
          {STATUS_LABELS[action.status]}
        </span>{' '}
        <span className="muted">
          to {action.target_system} · drafted by {action.created_by}
        </span>
      </p>

      {editing ? (
        <ActionEditForm action={action} onDone={() => setEditing(false)} />
      ) : (
        <PayloadView action={action} />
      )}

      {action.approved_by && (
        <p className="muted">
          Approved by {action.approved_by}, {formatTime(action.approved_at)}
        </p>
      )}
      {action.status === 'rejected' && (
        <p className="muted">
          Rejected by {action.rejected_by}
          {action.rejection_note && `: “${action.rejection_note}”`}
        </p>
      )}
      {action.status === 'executed' && action.result && (
        <p>
          Sent: <ExternalRef result={action.result} />{' '}
          <span className="muted">{String(action.result.message ?? '')}</span>
        </p>
      )}
      {action.status === 'executed' && action.type === 'mcp_tool' && (
        <McpToolResult action={action} />
      )}
      {action.status === 'failed' && (
        <p role="alert" className="form-error">
          Sending failed: {action.error}
        </p>
      )}

      {!editing && (
        <div className="form-actions">
          {action.status === 'draft' && (
            <>
              <Can permission="action:create">
                <button
                  type="button"
                  className="button--secondary"
                  onClick={() => setEditing(true)}
                >
                  Edit
                </button>
              </Can>
              {/* Separation of duties: the API refuses to let the drafter approve. */}
              <Can permission="action:approve">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => decide.mutate({ id: action.id, decision: 'approve' })}
                >
                  Approve
                </button>
              </Can>
            </>
          )}
          {action.status === 'approved' && (
            <Can permission="action:execute">
              <button
                type="button"
                disabled={busy}
                onClick={() => decide.mutate({ id: action.id, decision: 'execute' })}
              >
                Send
              </button>
            </Can>
          )}
          {(action.status === 'draft' || action.status === 'approved') && !rejecting && (
            <Can permission="action:approve">
              <button
                type="button"
                className="button--secondary"
                onClick={() => setRejecting(true)}
              >
                Reject
              </button>
            </Can>
          )}
        </div>
      )}

      {rejecting && (
        <form
          className="reject-form"
          aria-label={`Reject ${label}`}
          onSubmit={(event) => {
            event.preventDefault()
            decide.mutate(
              { id: action.id, decision: 'reject', note: note.trim() || null },
              { onSuccess: () => setRejecting(false) },
            )
          }}
        >
          <div className="form-field">
            <label htmlFor={`reject-${action.id}`}>Why reject it? (optional)</label>
            <input
              id={`reject-${action.id}`}
              value={note}
              onChange={(event) => setNote(event.target.value)}
              maxLength={2000}
            />
          </div>
          <div className="form-actions">
            <button type="submit" disabled={busy}>
              Reject
            </button>
            <button type="button" className="button--secondary" onClick={() => setRejecting(false)}>
              Cancel
            </button>
          </div>
        </form>
      )}
      {decide.isError && (
        <p role="alert" className="form-error">
          {decide.error.message}
        </p>
      )}
    </li>
  )
}

function PayloadView({ action }: { action: PendingAction }) {
  const payload = action.payload
  if (action.type === 'work_note') {
    return <pre className="action__text">{String(payload.text ?? '')}</pre>
  }
  if (action.type === 'mcp_tool') return <McpToolPayloadView action={action} />
  if (action.type === 'jira_defect') {
    return (
      <>
        <p>
          <strong>{String(payload.summary ?? '')}</strong>
        </p>
        <pre className="action__text">{String(payload.description ?? '')}</pre>
      </>
    )
  }
  return <pre className="action__text">{JSON.stringify(payload, null, 2)}</pre>
}

/** Edit a draft. Work notes have one text; defects a summary and a description. */
function ActionEditForm(props: { action: PendingAction; onDone: () => void }) {
  if (props.action.type === 'work_note') return <WorkNoteForm {...props} />
  if (props.action.type === 'jira_defect') return <DefectForm {...props} />
  if (props.action.type === 'mcp_tool') return <McpToolEditForm {...props} />
  return <PayloadView action={props.action} />
}

function useSave(action: PendingAction, onDone: () => void) {
  const edit = useEditAction(action.incident_id)
  return {
    edit,
    save: async (changes: Record<string, unknown>) => {
      try {
        await edit.mutateAsync({ id: action.id, payload: { ...action.payload, ...changes } })
        onDone()
      } catch {
        // edit.error holds the message; it's shown above the buttons.
      }
    },
  }
}

function WorkNoteForm(props: { action: PendingAction; onDone: () => void }) {
  const { edit, save } = useSave(props.action, props.onDone)
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<WorkNoteValues>({
    resolver: zodResolver(workNoteSchema),
    defaultValues: { text: String(props.action.payload.text ?? '') },
  })
  const id = `action-${props.action.id}-text`
  return (
    <form
      aria-label={`Edit work note #${props.action.id}`}
      onSubmit={(event) => void handleSubmit((values) => save({ text: values.text }))(event)}
      noValidate
    >
      <div className="form-field">
        <label htmlFor={id}>Work note</label>
        <textarea
          id={id}
          rows={10}
          aria-invalid={errors.text ? true : undefined}
          {...register('text')}
        />
        {errors.text && (
          <p className="form-error" role="alert">
            {errors.text.message}
          </p>
        )}
      </div>
      <EditButtons busy={isSubmitting} error={edit.error} onCancel={props.onDone} />
    </form>
  )
}

function DefectForm(props: { action: PendingAction; onDone: () => void }) {
  const { edit, save } = useSave(props.action, props.onDone)
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<JiraDefectValues>({
    resolver: zodResolver(jiraDefectSchema),
    defaultValues: {
      summary: String(props.action.payload.summary ?? ''),
      description: String(props.action.payload.description ?? ''),
    },
  })
  const id = `action-${props.action.id}`
  return (
    <form
      aria-label={`Edit Jira defect #${props.action.id}`}
      onSubmit={(event) => void handleSubmit((values) => save(values))(event)}
      noValidate
    >
      <div className="form-field">
        <label htmlFor={`${id}-summary`}>Summary</label>
        <input
          id={`${id}-summary`}
          aria-invalid={errors.summary ? true : undefined}
          {...register('summary')}
        />
        {errors.summary && (
          <p className="form-error" role="alert">
            {errors.summary.message}
          </p>
        )}
      </div>
      <div className="form-field">
        <label htmlFor={`${id}-description`}>Description</label>
        <textarea
          id={`${id}-description`}
          rows={10}
          aria-invalid={errors.description ? true : undefined}
          {...register('description')}
        />
        {errors.description && (
          <p className="form-error" role="alert">
            {errors.description.message}
          </p>
        )}
      </div>
      <EditButtons busy={isSubmitting} error={edit.error} onCancel={props.onDone} />
    </form>
  )
}

function EditButtons(props: { busy: boolean; error: Error | null; onCancel: () => void }) {
  return (
    <>
      {props.error && (
        <p role="alert" className="form-error">
          {props.error.message}
        </p>
      )}
      <div className="form-actions">
        <button type="submit" disabled={props.busy}>
          {props.busy ? 'Saving…' : 'Save draft'}
        </button>
        <button type="button" className="button--secondary" onClick={props.onCancel}>
          Cancel
        </button>
      </div>
    </>
  )
}

/** The outside system's reference, linked when it gave a web page (e.g. the
 * Jira issue an approved defect created, OPS-77). Only http(s) links. */
function ExternalRef({ result }: { result: Record<string, unknown> }) {
  const ref = String(result.external_ref ?? '')
  const url = typeof result.url === 'string' && /^https?:\/\//i.test(result.url) ? result.url : null
  if (!url) return <code>{ref}</code>
  return (
    <a href={url} target="_blank" rel="noopener noreferrer">
      <code>{ref}</code>
    </a>
  )
}
