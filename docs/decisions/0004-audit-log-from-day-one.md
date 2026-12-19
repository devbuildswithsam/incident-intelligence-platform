# 0004. Audit log from day one, append-only in the database

- **Status:** Accepted
- **Date:** 2026-12-03
- **Jira:** OPS-11

## Context

Incident Intelligence changes incidents and, from P3, proposes AI findings and actions
that engineers approve. People need to trust that history: who changed an
incident's priority, who approved an action, what the values were before. The
spec (Module 8) requires every important change to be recorded.

If audit logging is added later, every existing write path has to be found
and retrofitted, and some will be missed. Changes made before it existed
have no history at all.

## Decision

1. **Build the audit log in P1, before the first write endpoint (OPS-12).**
   Every service that changes data calls `AuditService` from the start.
2. **Same transaction as the change.** `AuditService.record()` only adds the
   event to the caller's database session. The caller's single `commit()`
   saves both, so a change can't exist without its audit event, or the
   other way round.
3. **Append-only, enforced by Postgres.** There are no update or delete
   functions or endpoints, and a trigger (migration 0003) rejects every
   `UPDATE`, `DELETE` and `TRUNCATE` on `audit_events`, even from raw SQL.
4. **Store only what changed** for updates (`before` / `after` hold the
   changed fields), and all values for creates.
5. **Actor:** the `AUDIT_DEFAULT_ACTOR` setting (default `local-engineer`)
   until user login exists.

## Alternatives considered

- **Add auditing later (P8):** less work now, but every write path would need
  retrofitting, and early history would be lost.
- **Application-only rule (no trigger):** simpler, but one careless query or
  a manual SQL session could rewrite history. The trigger costs about 15
  lines of SQL and no new tools.
- **Database privileges** (an app user without UPDATE/DELETE rights): stronger
  still, but needs separate database users and more setup for self-hosters.
  We can add it in P8 hardening.
- **Postgres row-change triggers that write the audit rows automatically:**
  they catch everything, but don't know *who* acted or *why* (note), and they
  mix business meaning ("status changed") with raw row data.
- **A library** (e.g. SQLAlchemy-Continuum, which keeps versions of rows):
  more machinery than we need, and harder to understand while learning.

## Consequences

- Every service that writes data must call `AuditService` in the same
  session. Tests should check the audit event, not just the change.
- Audit rows can't be cleaned up, not even in development. Do manual checks
  inside `BEGIN; ... ROLLBACK;`. Tests use a rolled-back transaction (see
  `tests/conftest.py`). Only dropping the table (a migration downgrade)
  removes rows.
- Never store secrets or raw log text in `before` / `after`: the audit log is
  kept forever and shown in the UI.
- `occurred_at` is the transaction's start time (`now()`), so events from one
  transaction share it. History is ordered by `occurred_at`, then `id`.
