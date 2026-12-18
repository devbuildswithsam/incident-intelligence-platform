import { useMutation, useQuery } from '@tanstack/react-query'

import { fetchIntegrations, runIncidentReads } from '../services/api'

// Integrations (P7): which ones are on, and the reads an engineer runs for an
// incident (OPS-76).

export function useIntegrations() {
  return useQuery({
    queryKey: ['integrations'],
    queryFn: ({ signal }) => fetchIntegrations(signal),
    staleTime: 60_000,
    retry: false,
  })
}

export function useIncidentReads(incidentId: number, name: string) {
  return useMutation({ mutationFn: () => runIncidentReads(incidentId, name) })
}
