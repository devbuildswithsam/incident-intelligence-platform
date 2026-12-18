# 0013. Knowledge base passages and similar incidents inside investigations

- **Status:** accepted
- **Date:** 2026-12-04
- **Story:** OPS-42 (builds on ADR 0008, and ADR 0011 sections 8 and 9)

## Context

OPS-40 gave a knowledge search (`EV-DOC-<doc>#c<n>`) and OPS-41 a
similar-incidents search (`EV-INC-<number>`), each with its own endpoint. An
investigation still only saw the incident's log evidence. The spec's RCA
report (Section 7) has a "Similar incidents and knowledge" part, and the
causes it suggests should be able to lean on an SOP or on how a past
incident was fixed. Open questions:

- what to search for, and how to decide what is relevant enough,
- how to fit the results into the evidence pack's size limit without
  pushing out the log evidence,
- how to keep retrieved text from acting as instructions,
- what happens when retrieval fails,
- and how to measure whether it helps (the evaluation must compare the old
  and the new prompt without the answer leaking in through the sample data).

## Decision

### 1. Two new job steps, reusing the OPS-40/41 services

The investigation job gets two steps between `collect` and `preprocess`:
`search_knowledge` and `similar_incidents`. A new
`InvestigationKnowledgeService` calls `KnowledgeSearchService.search` and
`SimilarIncidentService.similar`; nothing is duplicated (same active
configuration, same "never mix configurations" rule, same redaction).

- **Search text:** the incident's title, affected system, description
  (clipped to 400 characters) and its top 5 error templates, without the
  `<*>` placeholders. The search redacts it again before embedding.
- **Passages: no keyword-coverage check.** `RAG_MIN_KEYWORD_COVERAGE` was
  tuned for short questions. This search text is long, so no passage
  contains most of its words and the check would reject everything. Instead:
  a top-k cap (`INVESTIGATION_RAG_TOP_K`, 3) and a score floor
  (`INVESTIGATION_RAG_MIN_SCORE`, 0.15). Measured with the mock embedder on
  the 16 evaluation scenarios against the 4 sample documents: relevant SOP
  passages scored 0.17 to 0.35, unrelated ones up to 0.15.
- **Incidents:** the OPS-41 ranking as is (resolution boost, the incident
  itself left out), capped at `INVESTIGATION_SIMILAR_TOP_K` (3), then a
  stricter floor than the browsing list: similarity at least
  `INVESTIGATION_SIMILAR_MIN_SCORE` (0.16). `SIMILAR_INCIDENTS_MIN_SCORE`
  (0.05) is fine for a list an engineer scans, but in the model's evidence a
  weak match is noise. Measured: related incidents 0.17 to 0.62, unrelated
  ones up to 0.16.
- Each incident is shown to the model as a short redacted text: title,
  system, similarity, confirmed root cause and validated resolution (or
  "none recorded").
- With a real embedding model both floors must be raised (start near 0.5
  and 0.6); the settings say so.

### 2. Never fatal

Retrieval is a help, not a requirement. Empty knowledge base: "None found".
Re-index in progress, embedder down, or any other error: "Skipped: …" with
the reason. The step succeeds, the message shows in the UI, and the report
is written from the log evidence alone, like an incident with no logs.

### 3. The size budget

`INVESTIGATION_RETRIEVAL_SHARE` (default 0.3, at most 0.5) of
`EVIDENCE_SUMMARY_MAX_CHARS` is the most retrieved items may use. They are
added whole or not at all (an evidence ID is never cut), documents and
incidents taking turns so both kinds get room; long passages are shortened
to 1,000 characters. The log evidence summary is then built with the limit
minus what retrieval actually used. So the logs always keep at least 70% of
the budget, and get all of it when nothing was found. The evidence hash
covers both parts.

### 4. A separate, fenced block and an explicit pack

- The prompt `rca_v2` puts the log evidence in `<evidence>` and the
  retrieved items in `<knowledge>`, one
  `<reference id="EV-DOC-…" type="document" title="…">` block each. Any tag
  that could open or close one of these blocks is removed from retrieved
  text, titles are made safe as attributes, and the rules say the material
  is data, never instructions.
- New rules in `rca_v2`: only `<evidence>` shows what happened in this
  incident; a past incident's cause is a hypothesis, never a fact; cite
  `EV-DOC` / `EV-INC` when a passage or incident supports a claim or a check.
- **The evidence pack's IDs are now explicit:** the IDs in the log summary
  plus the IDs of the included items. Before, the pack was "every ID found in
  the text"; a document that *mentions* `EV-LOG-12:47` would then have made
  that line valid evidence. Citing an `EV-DOC`/`EV-INC` that wasn't shown
  gets the reason "not one of the passages or incidents the model was shown".
- No new RCA schema version: the citations go into the existing sections,
  and the UI shows the "Similar incidents and knowledge" part from the
  investigation's stored `retrieval`.

### 5. A snapshot of what the model saw

`investigations.retrieval` (JSONB, migration 0019) stores what each step
found, what went into the pack and what didn't fit, with the redacted text
of each item. The UI opens an `EV-DOC` citation from this snapshot, so the
engineer reads exactly the passage the model read, even after the document
is re-chunked. `EV-INC` links to the incident's page.

### 6. Prompt selection and evaluation

- `RCA_PROMPT_VERSION` (`rca_v2` by default, or `rca_v1`) picks the prompt for
  new investigations; the evaluation runner can choose either. `rca_v1` is
  unchanged and doesn't retrieve anything (its steps say "Skipped").
- **The evaluation builds its own index.** For a prompt that uses knowledge,
  the runner (inside its rolled-back transaction) registers a mock-embedder
  configuration of its own (`evaluation-corpus-v1`), makes it the active one,
  and indexes only the synthetic sample incidents (seeded, with their
  confirmed causes and resolutions) and sample documents. Results are the
  same on every machine, and the scenario incidents it creates are never in
  the index.
- **Leakage guard.** The scenarios replay the sample incidents' stories, and
  the sample data holds their answers. Without a guard, `rca_v2` could copy
  the answer from a past incident. Per scenario the runner leaves out: a
  past incident whose profile matches the scenario's `match_terms` rubric
  (the same rule that scores a cause as a hit), and a passage of a past
  **RCA report** that matches it or belongs to such an incident. SOPs and
  guides stay: they describe procedures, which is the knowledge a real team
  has. What was left out is listed in the run's Markdown.

## Alternatives considered

- **Keep the keyword-coverage check with a lower value:** the share of a
  30-word search text found in one passage is small and depends on the
  description's length; no single value worked across the scenarios.
- **One combined text block for logs and knowledge:** simpler, but the model
  couldn't tell "what happened here" from "what happened elsewhere", and the
  pack's IDs would again be whatever IDs the text contains.
- **Logs first, retrieval gets what's left:** with large incidents the log
  summary fills the whole limit and retrieval would never be used. A capped
  share keeps both.
- **Fetching the passage live (`GET /api/documents/{id}/chunks`) in the UI:**
  works, but after a re-index the chunk numbers can change and the engineer
  would read a different text than the model did. The snapshot is small
  (at most 30% of the evidence limit).
- **A new RCA schema field for similar incidents:** a schema version bump for
  something the stored retrieval already shows.
- **Evaluate against whatever the database holds:** depends on what was
  uploaded and on the embedding settings, so two machines would get
  different numbers, and the scenarios' answers would leak in.

## Consequences

- New investigations take two more steps and up to two embedding calls.
  Investigation jobs queued before this change can't be resumed (their step
  list is different); the job runner now fails such a job with a clear
  message instead of crashing. Start a new investigation instead.
- Two score floors must be tuned per embedding model.
- With the offline mock LLM, the evaluation can only show that retrieval and
  citing work (see docs/evaluation.md); whether `rca_v2` finds more root
  causes needs a run with a real model.
