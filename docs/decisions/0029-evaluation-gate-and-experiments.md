# 0029. One-command evaluation, a CI quality gate and LangSmith experiments

- **Status:** Accepted (IIAPP-9, under the owner's batch approval of the brief, sections 7.1 and 8).
- **Date:** 2026-12-19
- **Builds on:** [0021](0021-langsmith-tracing-and-experiments.md) (LangSmith tracing),
  [0022](0022-ragas-for-rag-evaluation.md) (Ragas), [0028](0028-in-house-guardrails.md)
  (guardrail measurement).

## Problem

The brief asks for:
- one command that runs the whole evaluation and writes a comparison of the v1
  baseline, the single agent and the multi-agent into `docs/evaluation.md`;
- a quality gate in CI that fails a pull request when a key score drops;
- the golden dataset in LangSmith, with experiments;
- engineers' feedback sent to the traces;
- RAG answers scored with Ragas, plus agent, safety and operations metrics.

An LLM judge costs money and gives noisy scores, so it can't be what blocks a
pull request.

## Simpler alternative

- **Run the 24 scenarios by hand and compare the JSON files.** That is what v1
  did, so nothing stops a regression from merging.
- **LangSmith's `evaluate()` as the runner.** That needs a LangSmith account and
  network access for every run, including CI. Our runner already works offline
  and records more (evidence, retrieval, agents).

## Decision

- **Our runner stays the source of truth.**
  - `python -m app.ai.evaluation.full` runs the guardrail measurement, the
    scenarios in both agent modes and the golden knowledge-base questions
    (`evaluation/questions/`). It writes the comparison between markers in
    `docs/evaluation.md`, so the hand-written history in that file stays.
  - Each run is still saved in `evaluation/results/`.
- **The quality gate uses the mock, never a judge.**
  - `python -m app.ai.evaluation.gate` runs a subset (six scenarios, both modes,
    the questions, the guardrails) with the offline mock model and embedder.
  - Its scores are deterministic, so a drop means the code changed. Thresholds
    are in `evaluation/quality-gate.yaml`, a reviewed file.
  - It runs as a step of the required `backend` CI job, so a red gate blocks the
    merge with no new branch-protection rule. It takes about 45 seconds.
- **Ragas in two parts.**
  - The ID-based context precision and recall need no model, so they run
    everywhere, including the gate.
  - Faithfulness, answer relevancy and the LLM context metrics need
    `EVAL_JUDGE_PROVIDER`/`EVAL_JUDGE_MODEL`. They run through a small adapter
    over our own LangChain chat model, which redacts every prompt.
  - With the mock they are "n/a", never fake numbers.
- **LangSmith is optional.**
  - `--langsmith` syncs the golden dataset (stable example IDs, so it updates
    instead of duplicating) and uploads each run as an experiment, with the
    per-example scores as feedback.
  - A report rating is sent as feedback on the investigation's traces. Each
    traced model call keeps its run ID (`llm_calls.trace_run_id`, migration 0036).
  - Everything goes through the redacting client.
- **Agent metrics come from the workflow itself.** The graph runner records every
  node it ran (`visited`). The evaluation checks rules every correct run follows:
  - the model is asked only after the evidence check;
  - the run ends with the report;
  - the critic reviews every draft;
  - no agent runs more than twice.

## Consequences

- A PR that breaks citations, the guardrails, the refusal on unanswerable
  questions, the agents' order or redaction can't merge.
- The gate can't see quality that only a real model shows (with the mock, the
  root-cause hit rate is 0% by design). Real-model runs stay a manual step with
  `--judge` and the configured model, and are compared in LangSmith.
- Ragas is only in the optional `eval` dependency group: CI installs it and the
  evaluation image is built with it (`EXTRA_GROUPS`), but the API image isn't.
  pip-audit checks every group.
- Raising a threshold is easy. Lowering one should be rare and explained in its PR.
