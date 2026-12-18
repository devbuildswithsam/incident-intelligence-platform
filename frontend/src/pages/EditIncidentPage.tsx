import { Link, useNavigate } from 'react-router'

import { IncidentForm } from '../components/IncidentForm'
import { LoadError } from '../components/LoadError'
import { useIncident, useUpdateIncident } from '../hooks/useIncident'
import { useIncidentId } from '../hooks/useIncidentId'
import { incidentToForm, toApiValue } from '../schemas/incidentForm'
import type { IncidentUpdate } from '../types/incident'

export function EditIncidentPage() {
  const id = useIncidentId()
  return id === null ? <LoadError error={null} /> : <EditIncident id={id} />
}

function EditIncident({ id }: { id: number }) {
  const navigate = useNavigate()
  const incident = useIncident(id)
  const update = useUpdateIncident(id)
  const detailUrl = `/incidents/${id}`

  if (incident.isPending) return <p role="status">Loading incident…</p>
  if (incident.isError) {
    return <LoadError error={incident.error} onRetry={() => void incident.refetch()} />
  }

  return (
    <section className="narrow-form">
      <p>
        <Link to={detailUrl}>← {incident.data.external_ref}</Link>
      </p>
      <h1>Edit {incident.data.external_ref}</h1>
      <IncidentForm
        mode="edit"
        defaultValues={incidentToForm(incident.data)}
        submitLabel="Save changes"
        onCancel={() => void navigate(detailUrl)}
        onSubmit={async (values, changed) => {
          // PATCH only what the user changed; nothing changed = nothing sent.
          if (changed.length > 0) {
            const changes = Object.fromEntries(
              changed.map((field) => [field, toApiValue(field, values)]),
            ) as IncidentUpdate
            await update.mutateAsync(changes)
          }
          await navigate(detailUrl)
        }}
      />
    </section>
  )
}
