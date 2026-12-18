import { MutationCache, QueryCache, QueryClient } from '@tanstack/react-query'

import { ME_KEY } from './auth/auth'
import { ApiError } from './services/api'

// One cache for the whole app.
// - staleTime: data younger than 30 s is shown without asking the server again.
// - retry: try a failed request once more before showing an error.
// - refetchOnWindowFocus: off, so switching browser tabs doesn't reload lists.
// - A 401 from any request means the session ended (signed out elsewhere,
//   expired, deactivated): ask "who am I?" again, and <RequireAuth> then
//   shows the sign-in page (OPS-87).
export function createQueryClient(): QueryClient {
  const onError = (error: unknown) => {
    if (error instanceof ApiError && error.status === 401) {
      void client.invalidateQueries({ queryKey: ME_KEY })
    }
  }
  const client: QueryClient = new QueryClient({
    queryCache: new QueryCache({ onError }),
    mutationCache: new MutationCache({ onError }),
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        retry: (failures, error) =>
          !(error instanceof ApiError && [401, 403].includes(error.status)) && failures < 1,
        refetchOnWindowFocus: false,
      },
    },
  })
  return client
}
