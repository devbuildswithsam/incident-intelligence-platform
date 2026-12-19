# 0030. One baseline migration instead of 36

- **Status:** Accepted (IIAPP-11, approved by the owner on 2026-12-19 with the clean-up list).
- **Date:** 2026-12-19

## Problem

The schema was built by 36 Alembic migrations: v1's 31 (from OPS-5 on) plus
the rebuild's (Qdrant, roles, agents, guardrails, LangSmith run IDs). A new
developer had to read all of them to understand the tables. Several added and
then removed things that no longer exist, for example pgvector's `vector`
extension and the `embedding` column that Qdrant replaced (ADR 0020).
Incident Intelligence starts from a fresh database, so nothing needs that history.

## Simpler alternative

**Keep the 36 migrations.** They work, and Alembic doesn't mind a long chain.
But they describe how v1 grew, not what this project is, and they keep code
alive (pgvector DDL, data fixes for statuses that no longer exist) that the
clean-up rule says to delete.

## Decision

- One migration, `0001_baseline.py`, creates today's schema.
  - It was generated from the models with `alembic revision --autogenerate`.
  - Two things were added by hand because the models can't describe them:
    the `incident_ref_seq` sequence (incident numbers from INC-10001) and the
    trigger that keeps `audit_events` append-only (ADR 0004).
- **Proven to be the same schema:**
  - a schema-only `pg_dump` of the old chain and of the baseline differ only
    in the unused pgvector extension (column order aside);
  - `alembic check` finds no difference between the models and the database.
- **One fix found on the way:** the `agent_mode` CHECK constraint (only
  `single` or `multi`) existed only in migration 0034. It is now declared on
  the `Investigation` model too, so the models are the whole truth again.
- The database keeps the `pgvector/pgvector` image (named in CLAUDE.md). The
  plain `postgres:16` image would work now too; switching is a separate
  decision.

## Consequences

- **An existing database can't be upgraded:** it is recorded at revision
  `0036`, which no longer exists. Since the same story renamed the database
  user (`opspilot` → `incident_intel`), the way forward is to start empty:
  `docker compose down -v`, then the README's quick start. The README's
  troubleshooting table says so.
- New schema changes add `0002_…` on top of the baseline, as before.
- `tests/test_migrations.py` checks that the baseline goes down to nothing and
  back up, with the sequence and the audit trigger, and that the models match it.
