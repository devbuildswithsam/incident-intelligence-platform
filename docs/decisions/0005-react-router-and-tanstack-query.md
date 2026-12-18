# 0005. React Router for pages, TanStack Query for server data

- **Status:** Accepted
- **Date:** 2026-12-03
- **Jira:** OPS-14

## Context

From P1 the frontend has several pages (incident list, incident detail,
system status) and loads lists that change with search, filters and paging.
We need:

1. **Real URLs** for pages and filters, so reload, the back button and shared
   links keep the view (e.g. `/incidents?status=New&priority=P1`).
2. **Server data handling:** loading and error states, retry, cancelling
   outdated requests, keeping the old page visible while the next loads, and
   refreshing lists after an edit (OPS-15).

The status page (OPS-6) used plain `fetch` in `useEffect`, which is fine for
one request but would be re-implemented by hand on every page.

## Decision

- **React Router** (`react-router`, v8) for routing. `BrowserRouter` is in
  `main.tsx`; the routes are in `App.tsx`. List filters live in the URL query
  string (`useSearchParams`), which is the single source of truth.
- **TanStack Query** (`@tanstack/react-query`, v5) for server data. One
  `QueryClient` (`src/queryClient.ts`, staleTime 30 s, 1 retry); one hook per
  resource (`src/hooks/useIncidents.ts`); `keepPreviousData` while paging.
- **No UI component library:** plain HTML controls and our own CSS.

Both libraries were named in the project's planned stack (CLAUDE.md) and were
approved for OPS-14.

## Alternatives considered

- **Swap pages with `useState`:** no new library, but no URLs, so reload and
  back lose your place, and links can't be shared.
- **Plain `fetch` + `useEffect` everywhere:** no new library, but each page
  would hand-write loading/error state, request cancelling, caching and
  refetching. That's easy to get subtly wrong (race conditions when filters
  change quickly).
- **SWR:** similar to TanStack Query and smaller, but has less built-in support
  for mutations and cache updates, which OPS-15 needs.
- **React Router "framework mode" / data loaders:** more powerful, but changes
  how the whole app is built. Plain component routing is enough for now.

## Consequences

- About 95 kB gzipped JavaScript in total (both libraries included).
- React Router 8 requires Node ≥ 22.22 (our CI and Docker use the latest
  Node 22).
- Tests render pages with `renderWithProviders` (`src/test/render.tsx`): a
  `MemoryRouter` plus a fresh `QueryClient` without retries per test.
- After a change (OPS-15), invalidate the `['incidents']` queries so lists
  refresh.
