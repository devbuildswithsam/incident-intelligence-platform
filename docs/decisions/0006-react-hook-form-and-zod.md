# 0006. React Hook Form and Zod for forms

- **Status:** Accepted
- **Date:** 2026-12-03
- **Jira:** OPS-15

## Context

OPS-15 adds the first real forms: create an incident and edit an incident.
Each form has 9 fields with rules (lengths, required choices, times not in the
future, detection/resolution not before the start). The form needs to:

1. Show each problem **next to its field**, as soon as the user tries to save.
2. Know **which fields changed**, so editing sends a PATCH with only those
   fields (the audit log then shows exactly what the engineer changed).
3. Show the **backend's 422 errors** next to the matching field too, because
   the backend checks the same rules again and is the final authority.

## Decision

- **React Hook Form** (`react-hook-form`) holds the form state: values,
  "dirty" (changed) fields, errors and the submitting state.
- **Zod** (`zod`, v4) describes the rules once, as a schema
  (`src/schemas/incidentForm.ts`). It mirrors `backend/app/schemas/incident.py`.
- **`@hookform/resolvers`** connects the two (`zodResolver`).
- Server errors: `ApiError.fieldErrors` (from the 422 `loc`) are put on the
  fields with `setError`. Anything else is shown above the buttons.

Both libraries were already named in the project's planned stack (CLAUDE.md:
"React Hook Form + Zod when needed"). They were approved for OPS-15.

Together with the libraries, the backend got a matching rule: start, detection
and resolution times more than 5 minutes in the future are rejected (the
5 minutes allow for clocks that disagree a little).

## Alternatives considered

- **Plain `useState` per field with hand-written checks:** no new libraries,
  and fine for one or two fields. With 9 fields, two modes (create/edit),
  cross-field time rules, "which fields changed" and server errors, it becomes
  a lot of hand-written state that is easy to get subtly wrong.
- **Only the browser's built-in validation (`required`, `minlength`):** can't
  express cross-field rules ("detected not before started"), the messages
  can't be controlled, and it doesn't help with server errors.
- **Formik + Yup:** similar idea, but Formik re-renders the whole form on every
  key press and is maintained less actively.

## Consequences

- Rules exist twice (Zod in the browser, Pydantic in the backend). The backend
  stays the authority. The browser copy only gives faster feedback, so a
  mismatch shows up as a server error next to the field, not as bad data.
- More JavaScript: the whole production bundle is now about 134 kB gzipped.
  Zod can be reused later for other forms (log upload in P2, settings).
- Tests fill forms with React Testing Library and `user-event`. Date-time
  inputs are set with `fireEvent.change`, because jsdom can't type into them.
