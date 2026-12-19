# Incident Intelligence – frontend

React + TypeScript + Vite, with React Router and TanStack Query
([ADR 0005](../docs/decisions/0005-react-router-and-tanstack-query.md)), and
React Hook Form + Zod for forms ([ADR 0006](../docs/decisions/0006-react-hook-form-and-zod.md)).
See the main [README](../README.md) for how to run the whole app.

```powershell
npm install          # install dependencies (first time)
npm run dev          # dev server on http://localhost:5173 (proxies /api to the backend)
npm test             # tests (Vitest + React Testing Library)
npm run lint         # lint (oxlint)
npm run format       # format (Prettier); format:check only verifies
npm run build        # type check + production build into dist/
```

Pages:

| URL                   | Page                                                                                                                                                                         |
| --------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `/`                   | redirects to `/incidents`                                                                                                                                                    |
| `/incidents`          | incident list: search, filters, sort, pages. All of them live in the URL, e.g. `/incidents?status=New&priority=P1`                                                           |
| `/incidents/new`      | create an incident (engineers and up; others get an explanation)                                                                                                             |
| `/incidents/:id`      | incident detail: fields, status change, audit history (incl. uploads, markers, investigations, causes, actions); `?tab=logs` / `timeline` / `investigations` open those tabs |
| `/incidents/:id/edit` | edit an incident (sends only the changed fields)                                                                                                                             |
| `/knowledge`          | knowledge base: ask (cited answer), search, upload documents and follow their ingestion, list with status and embedding model, search index status                           |
| `/status`             | system status (backend and database health)                                                                                                                                  |
| `/evaluation`         | evaluation results (leads and admins): v1 baseline vs single vs multi-agent, every saved run, per-scenario and per-question detail                                           |
| `/users`              | users and roles (admins)                                                                                                                                                     |
| `/account`            | your password and personal API tokens                                                                                                                                        |
| `/login`              | sign in                                                                                                                                                                      |

Layout:

- `src/services/api.ts`: API client (the only code that calls the backend)
- `src/types/`: TypeScript types matching the backend schemas
- `src/hooks/`: TanStack Query hooks (e.g. `useIncidents`, `useIncident`, `useUpdateIncident`)
- `src/schemas/`: Zod form rules (incident, marker and investigation forms, mirroring the backend schemas)
- `src/components/`: shared pieces (layout, badges, incident form, audit timeline)
- `src/components/logs/`: the Logs tab (upload, file list, entry viewer and filters, error groups);
  `logsView.ts` reads and writes its state in the URL
- `src/components/timeline/`: the shared incident timeline, the Timeline tab and the marker form
- `src/components/investigations/`: the Investigations tab (OPS-32):
  - Investigate button and live step progress (polls every second while running), Retry on failure
  - the report with clickable citations (log line, error group → its first sample line, marker → Timeline tab), invalid IDs struck through and "Unsupported" warnings
  - root cause status form (Confirmed/Rejected need a note) and the actions panel (draft, edit, approve, reject, send)
  - report history (model and prompt of each run)
  - feedback on each report and a "Feedback by prompt version" table (OPS-33)
- `src/components/ResolutionPanel.tsx`: the validated resolution on the Overview tab (OPS-33)
- `src/components/SimilarIncidentsPanel.tsx`: similar past incidents on the Overview tab (OPS-44)
- `src/components/knowledge/`: the Knowledge page (OPS-44): ask with cited answers, search, document
  upload and list, ingestion progress (polled while it runs), search index status and rebuild.
  `passages.ts` turns `[EV-DOC-…]` markers into citation buttons without ever rendering HTML;
  citations open the passage panel from `investigations/KnowledgeUsed.tsx`
- `src/components/JobSteps.tsx`: a background job's steps (investigations, ingestion, re-embedding)
- `src/utils/`: small helpers (e.g. `formatTime`, evidence IDs in `evidence.ts`)
- `src/pages/`: page components, with their `*.test.tsx` next to them
- `src/test/`: test setup, `renderWithProviders` (router + query client), `mockBackend`, `FakeXhr` (uploads) and fixtures

The backend address for the dev proxy comes from `API_PROXY_TARGET` (default
`http://127.0.0.1:8000`).

> Windows note: the dev server listens on `localhost` (it may be IPv6 `::1`).
> Open <http://localhost:5173>, not `127.0.0.1:5173`.
