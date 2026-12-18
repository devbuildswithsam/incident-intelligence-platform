import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import {
  askKnowledge,
  fetchDocument,
  fetchDocumentChunks,
  fetchDocuments,
  fetchIndexStatus,
  fetchSimilarIncidents,
  searchKnowledge,
  startReembed,
  uploadDocument,
} from '../services/api'
import type { DocumentCategory, DocumentStatus } from '../types/knowledge'

// Cache keys. Everything about the knowledge base starts with ['knowledge'], so
// one invalidateQueries refreshes the list, the details and the index status.
export const knowledgeKeys = {
  all: ['knowledge'] as const,
  documents: ['knowledge', 'documents'] as const,
  document: (id: number) => ['knowledge', 'document', id] as const,
  chunks: (id: number) => ['knowledge', 'chunks', id] as const,
  index: ['knowledge', 'index'] as const,
  similar: (incidentId: number) => ['incidents', 'similar', incidentId] as const,
}

/** While a document is being ingested (or the index rebuilt), check again this often (ms). */
export const INGESTION_POLL_MS = 1000

export function isIngesting(status: DocumentStatus): boolean {
  return status === 'uploaded' || status === 'processing'
}

/** All documents, newest first. Polled while one of them is still being ingested. */
export function useDocuments() {
  return useQuery({
    queryKey: knowledgeKeys.documents,
    queryFn: ({ signal }) => fetchDocuments(signal),
    refetchInterval: (query) =>
      query.state.data?.some((d) => isIngesting(d.status)) ? INGESTION_POLL_MS : false,
  })
}

/**
 * One document with its ingestion job. While it is uploaded or processing the
 * detail is loaded again every second, so the job's steps move on screen. When
 * it finishes, the list and the index status are refreshed too.
 */
export function useDocument(id: number | null) {
  const queryClient = useQueryClient()
  return useQuery({
    queryKey: knowledgeKeys.document(id ?? 0),
    queryFn: async ({ signal }) => {
      const before = queryClient.getQueryData<{ status: DocumentStatus }>(
        knowledgeKeys.document(id ?? 0),
      )
      const detail = await fetchDocument(id ?? 0, signal)
      if (before && isIngesting(before.status) && !isIngesting(detail.status)) {
        void queryClient.invalidateQueries({ queryKey: knowledgeKeys.documents })
        void queryClient.invalidateQueries({ queryKey: knowledgeKeys.index })
        void queryClient.invalidateQueries({ queryKey: knowledgeKeys.chunks(id ?? 0) })
      }
      return detail
    },
    enabled: id !== null,
    refetchInterval: (query) =>
      query.state.data && isIngesting(query.state.data.status) ? INGESTION_POLL_MS : false,
  })
}

/** The document's chunks and the embedding configuration that made them. */
export function useDocumentChunks(id: number | null, enabled = true) {
  return useQuery({
    queryKey: knowledgeKeys.chunks(id ?? 0),
    queryFn: ({ signal }) => fetchDocumentChunks(id ?? 0, signal),
    enabled: id !== null && enabled,
  })
}

/** Upload a document and track its progress (0..1) for the progress bar. */
export function useUploadDocument() {
  const queryClient = useQueryClient()
  const [progress, setProgress] = useState(0)
  const mutation = useMutation({
    mutationFn: (data: { file: File; title: string | null; category: DocumentCategory }) => {
      setProgress(0)
      return uploadDocument(data, setProgress)
    },
    onSuccess: (document) => {
      queryClient.setQueryData(knowledgeKeys.document(document.id), document)
      return queryClient.invalidateQueries({ queryKey: knowledgeKeys.documents })
    },
  })
  return { ...mutation, progress }
}

export function useSearchKnowledge() {
  return useMutation({ mutationFn: (query: string) => searchKnowledge(query) })
}

export function useAskKnowledge() {
  return useMutation({ mutationFn: (question: string) => askKnowledge(question) })
}

/** Is the index built with the configured embedding settings? Polled while a rebuild runs. */
export function useIndexStatus() {
  return useQuery({
    queryKey: knowledgeKeys.index,
    queryFn: ({ signal }) => fetchIndexStatus(signal),
    refetchInterval: (query) => {
      const status = query.state.data?.job?.status
      return status === 'queued' || status === 'running' ? INGESTION_POLL_MS : false
    },
  })
}

export function useStartReembed() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: startReembed,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: knowledgeKeys.all }),
  })
}

/** Similar past incidents (OPS-41). Not retried: a 503 means no embedding provider. */
export function useSimilarIncidents(incidentId: number) {
  return useQuery({
    queryKey: knowledgeKeys.similar(incidentId),
    queryFn: ({ signal }) => fetchSimilarIncidents(incidentId, signal),
    retry: false,
  })
}
