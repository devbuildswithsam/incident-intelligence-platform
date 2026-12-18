# 0022. Ragas for RAG answer quality, next to our own metrics

- **Status:** Accepted (decided in `PROJECT_BRIEF.md` section 6; recorded under IIAPP-1).
- **Date:** 2026-12-19
- **Jira:** IIAPP-1 (decision, baseline), IIAPP-9 (implementation).

## Context

v1's evaluation (24 synthetic scenarios, `app/ai/evaluation/`) measures root-cause hits,
citation validity, key evidence recall, retrieval recall@k and MRR, injection
resistance and an optional LLM judge. It doesn't measure the **quality of RAG answers**
in the standard way: is the answer faithful to the retrieved context, relevant to the
question, and did retrieval bring the right context (precision and recall)?

## Decision

- Use **Ragas** (0.4.x) for the RAG answer metrics: **faithfulness, answer relevancy,
  context precision, context recall** (the metric classes in `ragas.metrics.collections`).
- Ragas runs **next to** our own metrics, not instead of them: retrieval metrics
  (hit rate@k, MRR, nDCG@k), RCA metrics (citation validity, root cause found), agent,
  safety and operations metrics stay our own code (IIAPP-9).
- The **judge model is configurable** (`EVAL_JUDGE_PROVIDER`, `EVAL_JUDGE_MODEL`);
  the default is the mock or a local **Ollama** model, so evaluation costs nothing.
- Every text sent to the judge is redacted first (the same redactor as everywhere else).
- Results go into the one-command evaluation report and, when LangSmith is on, into
  the LangSmith experiment (ADR 0021).

Things to remember (checked 2026-12-19): in Ragas 0.4, `ragas.evaluate()` and the
`LangchainLLMWrapper` / `LangchainEmbeddingsWrapper` are **deprecated** in favour of the
`@experiment` decorator and `llm_factory` / `embedding_factory`. Ragas also pulls in
heavy dependencies (`datasets`, `instructor`, `langchain-community`), so it goes in an
optional `eval` dependency group, not in the runtime image.

## Alternatives considered

- **Only our own LLM judge** (v1's `--judge`). Free and already there, but custom;
  Ragas metrics are a common language and better tested.
- **DeepEval / TruLens.** Similar metrics; the brief settles on Ragas, and it works
  with LangChain models and LangSmith.
- **LangSmith evaluators only.** Good for running experiments, but we still need the
  metric definitions; Ragas provides them.

## Consequences

- An LLM judge is noisy: CI's quality gate uses the mock or cached results and our
  deterministic metrics; Ragas scores are compared between runs with the same judge.
- Heavy dependencies stay out of the runtime image.
