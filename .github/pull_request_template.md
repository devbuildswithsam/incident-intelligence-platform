## Jira

IIAPP-<!-- number -->: https://samarth-projects.atlassian.net/browse/IIAPP-<!-- number -->

## What

<!-- What does this PR change? List the main files, endpoints, tables, settings or commands. -->

## Why

<!-- Why is this change needed? Explain important decisions in simple words. -->

## How to test

<!-- Commands to run and what you should see. -->

```powershell

```

## Checklist (definition of done, PROJECT_BRIEF.md 9.1)

- [ ] One Jira story only; branch named `<type>/IIAPP-<n>-short-name`
- [ ] Commits follow `type(IIAPP-<n>): summary`
- [ ] Tests for the new behaviour, including **denied** cases for anything permission-related
- [ ] Lint, format and type checks pass; security scans pass (no new high findings)
- [ ] Every new endpoint has a permission requirement; every important change is audited
- [ ] No unredacted data reaches any model, embedding, re-ranker, LangSmith or judge
- [ ] Evaluation smoke run not worse than `evaluation/baseline-v1/` (from IIAPP-2 on)
- [ ] Settings in `config.py` and `.env.example`; no hard-coded keys, URLs or providers
- [ ] README / docs updated; new library or service? An ADR is in `docs/decisions/`
- [ ] No leftover v1 code: what this PR replaces is deleted in the same PR
- [ ] No secrets, `.env` files or real company/customer data; sample data is fictional
