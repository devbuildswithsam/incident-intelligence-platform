import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'

import {
  fetchErrorGroups,
  fetchLogEntries,
  fetchLogFacets,
  fetchLogFiles,
  fetchTimeline,
  uploadLogFile,
} from '../services/api'
import type { EntryQuery } from '../types/logs'
import { incidentKeys } from './useIncident'

export const ERROR_GROUP_LIMIT = 50

// Cache keys. All start with ['incidents', 'logs', id], so after an upload one
// invalidateQueries refreshes the files, entries, groups and timeline together.
export const logKeys = {
  all: (incidentId: number) => ['incidents', 'logs', incidentId] as const,
  files: (incidentId: number) => ['incidents', 'logs', incidentId, 'files'] as const,
  facets: (incidentId: number) => ['incidents', 'logs', incidentId, 'facets'] as const,
  entries: (incidentId: number, fileId: number, query: EntryQuery) =>
    ['incidents', 'logs', incidentId, 'entries', fileId, query] as const,
  groups: (incidentId: number) => ['incidents', 'logs', incidentId, 'groups'] as const,
  timeline: (incidentId: number) => ['incidents', 'logs', incidentId, 'timeline'] as const,
}

/** While a file waits for the worker to parse it, check the list this often (ms). */
export const PARSING_POLL_MS = 1000

/**
 * The incident's log files. Parsing runs in the background worker (OPS-27),
 * so while a file is still "uploaded" the list is loaded again every second.
 * When a file finishes, everything built from the entries (error groups,
 * timeline, facets, entries) and the History are loaded again too.
 */
export function useLogFiles(incidentId: number) {
  const queryClient = useQueryClient()
  const files = useQuery({
    queryKey: logKeys.files(incidentId),
    queryFn: ({ signal }) => fetchLogFiles(incidentId, signal),
    refetchInterval: (query) =>
      query.state.data?.some((file) => file.status === 'uploaded') ? PARSING_POLL_MS : false,
  })

  // IDs of the files that were still waiting the last time we looked.
  const waiting = useRef<Set<number> | null>(null)
  useEffect(() => {
    if (!files.data) return
    const now = new Set(files.data.filter((f) => f.status === 'uploaded').map((f) => f.id))
    const before = waiting.current
    waiting.current = now
    if (before && [...before].some((id) => !now.has(id))) {
      void queryClient.invalidateQueries({
        queryKey: logKeys.all(incidentId),
        predicate: (query) => query.queryKey[3] !== 'files', // the list is already fresh
      })
      void queryClient.invalidateQueries({ queryKey: incidentKeys.audit(incidentId) })
    }
  }, [files.data, incidentId, queryClient])

  return files
}

export function useLogFacets(incidentId: number) {
  return useQuery({
    queryKey: logKeys.facets(incidentId),
    queryFn: ({ signal }) => fetchLogFacets(incidentId, signal),
  })
}

/** One page of entries. While the next page loads, the previous one stays shown. */
export function useLogEntries(incidentId: number, fileId: number | null, query: EntryQuery) {
  return useQuery({
    queryKey: logKeys.entries(incidentId, fileId ?? 0, query),
    queryFn: ({ signal }) => fetchLogEntries(incidentId, fileId ?? 0, query, signal),
    enabled: fileId !== null,
    placeholderData: keepPreviousData,
  })
}

export function useErrorGroups(incidentId: number) {
  return useQuery({
    queryKey: logKeys.groups(incidentId),
    queryFn: ({ signal }) => fetchErrorGroups(incidentId, ERROR_GROUP_LIMIT, signal),
  })
}

export function useTimeline(incidentId: number) {
  return useQuery({
    queryKey: logKeys.timeline(incidentId),
    queryFn: ({ signal }) => fetchTimeline(incidentId, signal),
  })
}

/** Upload a file and track its progress (0..1) for the progress bar. */
export function useUploadLogFile(incidentId: number) {
  const queryClient = useQueryClient()
  const [progress, setProgress] = useState(0)
  const mutation = useMutation({
    mutationFn: (file: File) => {
      setProgress(0)
      return uploadLogFile(incidentId, file, setProgress)
    },
    onSuccess: async () => {
      // New entries, groups and timeline; the upload is also in the audit history.
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: logKeys.all(incidentId) }),
        queryClient.invalidateQueries({ queryKey: incidentKeys.audit(incidentId) }),
      ])
    },
  })
  return { ...mutation, progress }
}
