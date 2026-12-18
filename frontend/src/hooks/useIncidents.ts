import { keepPreviousData, useQuery } from '@tanstack/react-query'

import { fetchIncidents } from '../services/api'
import type { IncidentListParams } from '../types/incident'

/**
 * Load one page of incidents with TanStack Query.
 *
 * - queryKey: the cache key. Different params mean a different cache entry, and
 *   coming back to the same filters shows the cached page instantly.
 * - signal: TanStack Query cancels the request if the params change first.
 * - placeholderData: keepPreviousData keeps the old rows on screen while the
 *   next page or filter loads, so the table doesn't flash empty.
 */
export function useIncidents(params: IncidentListParams) {
  return useQuery({
    queryKey: ['incidents', params],
    queryFn: ({ signal }) => fetchIncidents(params, signal),
    placeholderData: keepPreviousData,
  })
}
