import { useMutation, useQueryClient } from '@tanstack/react-query'

import { createMarker, deleteMarker } from '../services/api'
import type { MarkerCreate } from '../types/logs'
import { incidentKeys } from './useIncident'
import { logKeys } from './useLogs'

// Markers are shown through the timeline (GET .../timeline), so after a change
// the timeline is loaded again (everything under logKeys.all includes it), and
// so is the incident's History, which lists marker additions and deletions.

function useRefreshAfterMarkerChange(incidentId: number) {
  const queryClient = useQueryClient()
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: logKeys.all(incidentId) }),
      queryClient.invalidateQueries({ queryKey: incidentKeys.audit(incidentId) }),
    ])
}

export function useCreateMarker(incidentId: number) {
  const refresh = useRefreshAfterMarkerChange(incidentId)
  return useMutation({
    mutationFn: (data: MarkerCreate) => createMarker(incidentId, data),
    onSuccess: refresh,
  })
}

export function useDeleteMarker(incidentId: number) {
  const refresh = useRefreshAfterMarkerChange(incidentId)
  return useMutation({
    mutationFn: (markerId: number) => deleteMarker(incidentId, markerId),
    onSuccess: refresh,
  })
}
