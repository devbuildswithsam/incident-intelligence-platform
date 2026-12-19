import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { createApiToken, fetchApiTokens, revokeApiToken } from '../services/api'
import type { Permission } from '../types/auth'

const TOKENS_KEY = ['auth', 'tokens'] as const

/** Your own API tokens (OPS-88). */
export function useApiTokens() {
  return useQuery({ queryKey: TOKENS_KEY, queryFn: ({ signal }) => fetchApiTokens(signal) })
}

export function useCreateApiToken() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({
      name,
      expiresInDays,
      scopes,
    }: {
      name: string
      expiresInDays: number | null
      scopes: Permission[]
    }) => createApiToken(name, expiresInDays, scopes),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: TOKENS_KEY }),
  })
}

export function useRevokeApiToken() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: revokeApiToken,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: TOKENS_KEY }),
  })
}
