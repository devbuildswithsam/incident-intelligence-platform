import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import {
  answerInvestigation,
  approveAction,
  changeRootCauseStatus,
  createAction,
  draftActions,
  editAction,
  executeAction,
  fetchActions,
  fetchMcpServers,
  fetchInvestigations,
  rejectAction,
  retryJob,
  startInvestigation,
} from '../services/api'
import type { ActionType, Investigation, RootCauseStatus } from '../types/investigation'
import { incidentKeys } from './useIncident'

// Cache keys under ['incidents', ...], like the rest of the incident's data.
export const investigationKeys = {
  list: (incidentId: number) => ['incidents', 'investigations', incidentId] as const,
  actions: (incidentId: number) => ['incidents', 'actions', incidentId] as const,
}

/** While an investigation is queued or running, check its progress this often (ms). */
export const INVESTIGATION_POLL_MS = 1000

/** While one waits for an answer, check now and then: the question can time out (OPS-64). */
export const WAITING_POLL_MS = 15000

export function isRunning(investigation: Investigation): boolean {
  return investigation.status === 'queued' || investigation.status === 'running'
}

export function isWaiting(investigation: Investigation): boolean {
  return investigation.status === 'waiting'
}

/**
 * The incident's investigations, newest first. The AI runs in the background
 * worker, so while one is queued or running the list is loaded again every
 * second: that's how the step progress moves on screen.
 */
export function useInvestigations(incidentId: number) {
  return useQuery({
    queryKey: investigationKeys.list(incidentId),
    queryFn: ({ signal }) => fetchInvestigations(incidentId, signal),
    refetchInterval: (query) => {
      const list = query.state.data ?? []
      if (list.some(isRunning)) return INVESTIGATION_POLL_MS
      return list.some(isWaiting) ? WAITING_POLL_MS : false
    },
  })
}

/** After any change: the investigations, the actions and the History are loaded again. */
function useRefresh(incidentId: number) {
  const queryClient = useQueryClient()
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: investigationKeys.list(incidentId) }),
      queryClient.invalidateQueries({ queryKey: investigationKeys.actions(incidentId) }),
      queryClient.invalidateQueries({ queryKey: incidentKeys.audit(incidentId) }),
      // The resolution form lists the confirmed causes.
      queryClient.invalidateQueries({ queryKey: ['incidents', 'root-causes', incidentId] }),
    ])
}

export function useStartInvestigation(incidentId: number) {
  return useMutation({
    mutationFn: () => startInvestigation(incidentId),
    onSuccess: useRefresh(incidentId),
  })
}

export function useAnswerInvestigation(incidentId: number) {
  return useMutation({
    mutationFn: (answer: { investigationId: number; option: string }) =>
      answerInvestigation(answer.investigationId, answer.option),
    onSuccess: useRefresh(incidentId),
  })
}

export function useRetryInvestigation(incidentId: number) {
  return useMutation({
    mutationFn: (jobId: number) => retryJob(jobId),
    onSuccess: useRefresh(incidentId),
  })
}

export function useChangeRootCauseStatus(incidentId: number) {
  return useMutation({
    mutationFn: (change: { id: number; status: RootCauseStatus; note: string | null }) =>
      changeRootCauseStatus(change.id, change.status, change.note),
    onSuccess: useRefresh(incidentId),
  })
}

export function useActions(incidentId: number) {
  return useQuery({
    queryKey: investigationKeys.actions(incidentId),
    queryFn: ({ signal }) => fetchActions(incidentId, signal),
  })
}

export function useDraftActions(incidentId: number) {
  return useMutation({
    mutationFn: (investigationId: number) => draftActions(investigationId),
    onSuccess: useRefresh(incidentId),
  })
}

/** An engineer drafts an action by hand (OPS-72: a call to an external write tool). */
export function useCreateAction(incidentId: number) {
  return useMutation({
    mutationFn: (draft: { type: ActionType; payload: Record<string, unknown> }) =>
      createAction(incidentId, draft.type, draft.payload),
    onSuccess: useRefresh(incidentId),
  })
}

/** The configured MCP servers and their tools; asked only when needed (it calls each server). */
export function useMcpServers(enabled: boolean) {
  return useQuery({
    queryKey: ['mcp-servers'],
    queryFn: ({ signal }) => fetchMcpServers(signal),
    enabled,
    staleTime: 60_000,
  })
}

export function useEditAction(incidentId: number) {
  return useMutation({
    mutationFn: (edit: { id: number; payload: Record<string, unknown> }) =>
      editAction(edit.id, edit.payload),
    onSuccess: useRefresh(incidentId),
  })
}

export type ActionDecision =
  | { id: number; decision: 'approve' }
  | { id: number; decision: 'execute' }
  | { id: number; decision: 'reject'; note: string | null }

export function useDecideAction(incidentId: number) {
  return useMutation({
    mutationFn: (decision: ActionDecision) => {
      if (decision.decision === 'approve') return approveAction(decision.id)
      if (decision.decision === 'execute') return executeAction(decision.id)
      return rejectAction(decision.id, decision.note)
    },
    onSuccess: useRefresh(incidentId),
  })
}
