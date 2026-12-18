import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { createIncident, fetchIncident, fetchIncidentAudit, updateIncident } from '../services/api'
import type { IncidentCreate, IncidentUpdate } from '../types/incident'

// Cache keys. All start with "incidents", so one invalidateQueries(['incidents'])
// after a change refreshes the list, the detail and the audit history together.
export const incidentKeys = {
  all: ['incidents'] as const,
  detail: (id: number) => ['incidents', 'detail', id] as const,
  audit: (id: number) => ['incidents', 'audit', id] as const,
}

export function useIncident(id: number) {
  return useQuery({
    queryKey: incidentKeys.detail(id),
    queryFn: ({ signal }) => fetchIncident(id, signal),
  })
}

export function useIncidentAudit(id: number) {
  return useQuery({
    queryKey: incidentKeys.audit(id),
    queryFn: ({ signal }) => fetchIncidentAudit(id, signal),
  })
}

/** useMutation: for requests that change data (POST, PATCH), run on demand. */
export function useCreateIncident() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (data: IncidentCreate) => createIncident(data),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: incidentKeys.all }),
  })
}

export function useUpdateIncident(id: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (changes: IncidentUpdate) => updateIncident(id, changes),
    onSuccess: async (updated) => {
      // Show the new values at once, then refresh lists and the audit history.
      queryClient.setQueryData(incidentKeys.detail(id), updated)
      await queryClient.invalidateQueries({ queryKey: incidentKeys.all })
    },
  })
}
