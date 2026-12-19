import { useQuery } from '@tanstack/react-query'

import { fetchEvaluationComparison, fetchEvaluationRun, fetchEvaluationRuns } from '../services/api'

/** The v1 baseline next to the newest single and multi runs (IIAPP-10). */
export function useEvaluationComparison() {
  return useQuery({
    queryKey: ['evaluation', 'comparison'],
    queryFn: ({ signal }) => fetchEvaluationComparison(signal),
  })
}

/** Every saved evaluation run, newest first. */
export function useEvaluationRuns() {
  return useQuery({
    queryKey: ['evaluation', 'runs'],
    queryFn: ({ signal }) => fetchEvaluationRuns(signal),
  })
}

/** One run in detail; nothing is fetched until a run is chosen. */
export function useEvaluationRun(runId: string | null) {
  return useQuery({
    queryKey: ['evaluation', 'runs', runId],
    queryFn: ({ signal }) => fetchEvaluationRun(runId ?? '', signal),
    enabled: runId !== null,
  })
}
