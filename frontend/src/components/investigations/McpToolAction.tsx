import { zodResolver } from '@hookform/resolvers/zod'
import { useForm, useWatch, type FieldErrors, type UseFormRegister } from 'react-hook-form'

import { useCreateAction, useEditAction, useMcpServers } from '../../hooks/useInvestigations'
import {
  mcpToolSchema,
  parseJsonObject,
  type McpToolValues,
} from '../../schemas/investigationForms'
import type { PendingAction } from '../../types/investigation'
import { prettyJson } from '../../utils/format'

// Actions for external MCP *write* tools (OPS-72), e.g. acknowledging an
// alert in the monitoring system. An engineer drafts one here; like every
// action it runs only after someone approves it and presses "Send".

/** What the action will call, with which arguments. */
export function McpToolPayloadView({ action }: { action: PendingAction }) {
  const payload = action.payload
  return (
    <>
      <p>
        <code>
          {String(payload.server ?? '')} · {String(payload.tool ?? '')}
        </code>
        {payload.reason ? <span className="muted"> · {String(payload.reason)}</span> : null}
      </p>
      <pre className="action__text">{JSON.stringify(payload.arguments ?? {}, null, 2)}</pre>
    </>
  )
}

/** The answer of an executed external tool action (untrusted text: plain text only). */
export function McpToolResult({ action }: { action: PendingAction }) {
  const text = action.result?.result
  if (typeof text !== 'string' || text === '') return null
  return (
    <details className="tool-result">
      <summary>The tool’s answer</summary>
      <pre className="code-block">{prettyJson(text)}</pre>
    </details>
  )
}

/** Draft a new external tool action: pick a write tool, give its arguments. */
export function McpToolDraftForm(props: { incidentId: number; onDone: () => void }) {
  const servers = useMcpServers(true)
  const create = useCreateAction(props.incidentId)
  const {
    register,
    handleSubmit,
    control,
    formState: { errors, isSubmitting },
  } = useForm<McpToolValues>({
    resolver: zodResolver(mcpToolSchema),
    defaultValues: { target: '', arguments: '{}', reason: '' },
  })

  const target = useWatch({ control, name: 'target' })

  const writeTools = (Array.isArray(servers.data) ? servers.data : []).flatMap((server) =>
    server.tools
      .filter((tool) => tool.access === 'write' && tool.offered)
      .map((tool) => ({ value: `${server.name}/${tool.name}`, server: server.name, tool })),
  )
  const chosen = writeTools.find((option) => option.value === target)

  const submit = async (values: McpToolValues) => {
    const [server, ...rest] = values.target.split('/')
    try {
      await create.mutateAsync({
        type: 'mcp_tool',
        payload: {
          server,
          tool: rest.join('/'),
          arguments: parseJsonObject(values.arguments) ?? {},
          reason: values.reason.trim() || null,
        },
      })
      props.onDone()
    } catch {
      // create.error holds the message; it's shown above the buttons.
    }
  }

  if (servers.isPending) return <p role="status">Asking the MCP servers for their tools…</p>
  if (servers.isError) {
    return (
      <p role="alert" className="form-error">
        Couldn't load the MCP servers: {servers.error.message}
      </p>
    )
  }
  if (writeTools.length === 0) {
    return (
      <p className="muted">
        No external write tools are configured. Add them to a server's <code>write_tools</code> in{' '}
        <code>MCP_SERVERS</code>.{' '}
        <button type="button" className="button--secondary" onClick={props.onDone}>
          Close
        </button>
      </p>
    )
  }

  return (
    <form
      className="mcp-action-form"
      aria-label="Draft an external tool action"
      onSubmit={(event) => void handleSubmit(submit)(event)}
      noValidate
    >
      <div className="form-field">
        <label htmlFor="mcp-action-target">Write tool</label>
        <select
          id="mcp-action-target"
          aria-invalid={errors.target ? true : undefined}
          {...register('target')}
        >
          <option value="">Choose…</option>
          {writeTools.map((option) => (
            <option key={option.value} value={option.value}>
              {option.server} · {option.tool.name}
            </option>
          ))}
        </select>
        {chosen?.tool.description && (
          // The server's own words: untrusted, plain text only.
          <p className="muted">{chosen.tool.description}</p>
        )}
        {errors.target && (
          <p className="form-error" role="alert">
            {errors.target.message}
          </p>
        )}
      </div>
      <ArgumentFields register={register} errors={errors} />
      {create.error && (
        <p role="alert" className="form-error">
          {create.error.message}
        </p>
      )}
      <div className="form-actions">
        <button type="submit" disabled={isSubmitting}>
          {isSubmitting ? 'Drafting…' : 'Draft (needs approval)'}
        </button>
        <button type="button" className="button--secondary" onClick={props.onDone}>
          Cancel
        </button>
      </div>
    </form>
  )
}

/** Edit a draft's arguments and reason (the tool itself stays). */
export function McpToolEditForm(props: { action: PendingAction; onDone: () => void }) {
  const edit = useEditAction(props.action.incident_id)
  const payload = props.action.payload
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<McpToolValues>({
    resolver: zodResolver(mcpToolSchema),
    defaultValues: {
      target: `${String(payload.server)}/${String(payload.tool)}`,
      arguments: JSON.stringify(payload.arguments ?? {}, null, 2),
      reason: String(payload.reason ?? ''),
    },
  })
  const submit = async (values: McpToolValues) => {
    try {
      await edit.mutateAsync({
        id: props.action.id,
        payload: {
          ...payload,
          arguments: parseJsonObject(values.arguments) ?? {},
          reason: values.reason.trim() || null,
        },
      })
      props.onDone()
    } catch {
      // edit.error holds the message.
    }
  }
  return (
    <form
      aria-label={`Edit external tool action #${props.action.id}`}
      onSubmit={(event) => void handleSubmit(submit)(event)}
      noValidate
    >
      <p>
        <code>
          {String(payload.server)} · {String(payload.tool)}
        </code>
      </p>
      <ArgumentFields register={register} errors={errors} idPrefix={`action-${props.action.id}`} />
      {edit.error && (
        <p role="alert" className="form-error">
          {edit.error.message}
        </p>
      )}
      <div className="form-actions">
        <button type="submit" disabled={isSubmitting}>
          {isSubmitting ? 'Saving…' : 'Save draft'}
        </button>
        <button type="button" className="button--secondary" onClick={props.onDone}>
          Cancel
        </button>
      </div>
    </form>
  )
}

function ArgumentFields(props: {
  register: UseFormRegister<McpToolValues>
  errors: FieldErrors<McpToolValues>
  idPrefix?: string
}) {
  const id = props.idPrefix ?? 'mcp-action'
  return (
    <>
      <div className="form-field">
        <label htmlFor={`${id}-arguments`}>Arguments (JSON)</label>
        <textarea
          id={`${id}-arguments`}
          rows={5}
          spellCheck={false}
          aria-invalid={props.errors.arguments ? true : undefined}
          {...props.register('arguments')}
        />
        {props.errors.arguments && (
          <p className="form-error" role="alert">
            {props.errors.arguments.message}
          </p>
        )}
      </div>
      <div className="form-field">
        <label htmlFor={`${id}-reason`}>Why (optional)</label>
        <input
          id={`${id}-reason`}
          aria-invalid={props.errors.reason ? true : undefined}
          {...props.register('reason')}
        />
        {props.errors.reason && (
          <p className="form-error" role="alert">
            {props.errors.reason.message}
          </p>
        )}
      </div>
    </>
  )
}
