import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import {
  fetchFeedbackSummary,
  fetchReportFeedback,
  fetchResolution,
  fetchRootCauses,
  saveResolution,
  sendReportFeedback,
} from '../services/api'
import type { Rating } from '../types/investigation'
import { incidentKeys } from './useIncident'

export const feedbackKeys = {
  report: (reportId: number) => ['feedback', 'report', reportId] as const,
  summary: ['feedback', 'summary'] as const,
  resolution: (incidentId: number) => ['incidents', 'resolution', incidentId] as const,
  rootCauses: (incidentId: number) => ['incidents', 'root-causes', incidentId] as const,
}

export function useReportFeedback(reportId: number) {
  return useQuery({
    queryKey: feedbackKeys.report(reportId),
    queryFn: ({ signal }) => fetchReportFeedback(reportId, signal),
  })
}

export function useSendFeedback(reportId: number, incidentId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (data: { rating: Rating; comment: string | null }) =>
      sendReportFeedback(reportId, data.rating, data.comment),
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: feedbackKeys.report(reportId) }),
        queryClient.invalidateQueries({ queryKey: feedbackKeys.summary }),
        queryClient.invalidateQueries({ queryKey: incidentKeys.audit(incidentId) }),
      ]),
  })
}

export function useFeedbackSummary() {
  return useQuery({
    queryKey: feedbackKeys.summary,
    queryFn: ({ signal }) => fetchFeedbackSummary(signal),
  })
}

export function useRootCauses(incidentId: number) {
  return useQuery({
    queryKey: feedbackKeys.rootCauses(incidentId),
    queryFn: ({ signal }) => fetchRootCauses(incidentId, signal),
  })
}

export function useResolution(incidentId: number) {
  return useQuery({
    queryKey: feedbackKeys.resolution(incidentId),
    queryFn: ({ signal }) => fetchResolution(incidentId, signal),
  })
}

export function useSaveResolution(incidentId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (data: { text: string; root_cause_id: number | null }) =>
      saveResolution(incidentId, data),
    onSuccess: async (saved) => {
      queryClient.setQueryData(feedbackKeys.resolution(incidentId), saved)
      await queryClient.invalidateQueries({ queryKey: incidentKeys.audit(incidentId) })
    },
  })
}
