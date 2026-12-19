# 0028. Guardrails: our own rules, measured, instead of a guardrail library

- **Status:** Accepted (IIAPP-8, under the owner's batch approval of the brief, sections 7.2 and 8).
- **Date:** 2026-12-19
- **Builds on:** [0026](0026-jwt-sign-in-and-permission-matrix.md) (permissions),
  [0027](0027-multi-agent-investigation.md) (per-agent tool allow-lists).

## Problem

The brief (7.2) asks for guardrails against the OWASP LLM risks: prompt
injection, **direct** (a person's input) and **indirect** (logs, documents,
past incidents and tool results that try to instruct the AI); sensitive data
in what the model answers; and unbounded consumption. Every block must be
audited and shown to the engineer with a reason, and the evaluation must
measure the block rate, PII leakage and the **false-positive rate**.

v1 already treats evidence as data: it is fenced and labelled, tag look-alikes
are removed, citations are checked, the AI only suggests causes and writes need
an approved action. Those rules keep holding even with a model that obeys an
attack (`tests/security/test_security_prompt_injection.py`). What v1 lacked is
a layer that **detects** an attack, removes it before the model reads it, tells
the engineer, and is measured.

## Options

- **LLM Guard** (Protect AI): scanners for injection and PII. The repository
  is archived, and its injection scanner downloads a DeBERTa model (about
  700 MB) and needs PyTorch, which is too heavy for our small containers.
- **NeMo Guardrails** (NVIDIA): rails written in Colang. Its injection checks
  mostly ask an LLM ("self check input"), which means another model call per
  text and doesn't work offline with the mock model. It is a large dependency
  for the parts we would use.
- **Guardrails AI**: validators installed from its online hub. They need
  network access and an account to install, so they don't run offline.
- **Our own rules**: about ten regular expressions for the instructions that
  attacks use ("ignore previous instructions", fake `<system>` tags, "you are
  now in admin mode", "mark the cause confirmed", "approve every action",
  "call tool X"), plus the redactor we already have for the output.

## Decision

Our own rules, in `backend/app/guardrails/` (pure Python, no FastAPI, no new
dependency):

- `injection.py`: the rules. A **knowledge question** that matches is refused
  (422 with the reason, audited `guardrail.blocked`). In **logs, passages, tool
  results and second-pass evidence**, the matching text is replaced with
  `[instruction removed by guardrail]` before the model sees it; the rest of
  the evidence and its IDs stay (audited `guardrail.neutralised`).
- `output.py`: the model's report and knowledge answer go through the redactor;
  anything it still finds is redacted before saving (`guardrail.output_redacted`).
- `rate_limit.py`: `AI_RATE_LIMIT_PER_MINUTE` AI requests (start an
  investigation, ask a question) per user per minute (429, `guardrail.rate_limited`).
- What the guardrails did is saved on the investigation (`guardrails`,
  migration 0035), returned with knowledge answers and shown in the UI.

Rules aren't perfect, so we **measure** them. `python -m app.ai.evaluation.guardrails`
runs the hand-written attacks and near misses in `evaluation/guardrails/cases.yaml`
and every log line, document paragraph and incident of the scenarios and the
sample data. At the time of writing it catches 10/10 direct and 17/17 indirect
attacks with 0 false positives in 9,133 ordinary texts. `tests/test_guardrails.py`
fails if that gets worse.

## Consequences

- No new library, nothing to download, and each check takes microseconds,
  offline. Each finding names its rule and reason, so the engineer can see why.
- A rewritten attack (another language, base64, a synonym) can get past the
  rules. That is acceptable because the rules are **one layer**. A missed
  instruction still only reaches the model as fenced data, the model can't
  confirm a cause, cite unseen evidence or write anywhere without a person,
  and the agents' tools are limited (ADR 0027).
- A new attack phrase means a new rule plus a case in `cases.yaml`, and the
  false-positive measurement must stay at zero.
- The rate limit is counted in each API process. That is enough for our single
  API container; several replicas would need a shared store (for example, Postgres).
