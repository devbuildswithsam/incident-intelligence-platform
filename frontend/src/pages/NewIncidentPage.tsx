import { Link, useNavigate } from 'react-router'

import { IncidentForm } from '../components/IncidentForm'
import { useCreateIncident } from '../hooks/useIncident'
import { emptyIncidentForm, localInputToIso } from '../schemas/incidentForm'
import type { Priority } from '../types/incident'

export function NewIncidentPage() {
  const navigate = useNavigate()
  const create = useCreateIncident()

  return (
    <section className="narrow-form">
      <p>
        <Link to="/incidents">← All incidents</Link>
      </p>
      <h1>New incident</h1>
      <IncidentForm
        mode="create"
        defaultValues={emptyIncidentForm}
        submitLabel="Create incident"
        onCancel={() => void navigate('/incidents')}
        onSubmit={async (values) => {
          const created = await create.mutateAsync({
            title: values.title.trim(),
            description: values.description.trim(),
            priority: values.priority as Priority,
            category: values.category,
            affected_system: values.affected_system.trim(),
            environment: values.environment,
            started_at: localInputToIso(values.started_at),
            detected_at: localInputToIso(values.detected_at),
          })
          await navigate(`/incidents/${created.id}`)
        }}
      />
    </section>
  )
}
