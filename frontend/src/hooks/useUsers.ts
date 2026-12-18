import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { createUser, fetchUsers, setUserPassword, updateUser } from '../services/api'
import type { Role } from '../types/auth'

const USERS_KEY = ['users'] as const

/** All users (admins only, OPS-86). */
export function useUsers() {
  return useQuery({ queryKey: USERS_KEY, queryFn: ({ signal }) => fetchUsers(signal) })
}

export function useCreateUser() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: createUser,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: USERS_KEY }),
  })
}

export function useUpdateUser() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({
      id,
      changes,
    }: {
      id: number
      changes: { role?: Role; is_active?: boolean; display_name?: string }
    }) => updateUser(id, changes),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: USERS_KEY }),
  })
}

export function useSetUserPassword() {
  return useMutation({
    mutationFn: ({ id, password }: { id: number; password: string }) =>
      setUserPassword(id, password),
  })
}
