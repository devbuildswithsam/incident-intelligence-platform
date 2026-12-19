"""Scoring RCA reports against the evaluation ground truth (OPS-35).

Plain functions on plain data, no database: the runner (run.py) collects the
facts of each investigation, these functions turn them into scores, a
scorecard, a comparison with the previous run, and a Markdown summary.

Metrics (spec Module 8):

- **Root cause hit, top-1 / top-3:** does the first (or one of the first
  three) suspected cause match the planted one? The `match_terms` rubric
  decides first; the optional LLM judge only reviews what the rubric
  rejected. Only scenarios with a known cause count.
- **Citation validity:** the report's citation score (OPS-29): the share of
  cited IDs that are in the evidence pack.
- **Key evidence recall:** the share of key evidence lines the report cites,
  directly or through their error group (a group ID or another line of the
  same group). `key_evidence_available` says how many were in the evidence
  pack at all: a miss there is preprocessing's fault, not the model's.
- **No confirmed hypothesis:** the AI only ever says "suspected".
- **Insufficient-evidence handling** (unclear scenarios only): no cause with
  high confidence, and every expected missing item is mentioned, in the
  model's missing evidence or the evidence check's gaps (OPS-62).
- **Latency, tokens, cost:** from the run and the recorded LLM calls.
- **Knowledge (OPS-42, rca_v2):** how many retrieved passages and past
  incidents went into the evidence pack, and the share of reports that cite
  at least one of them (EV-DOC / EV-INC). The Markdown lists them per
  scenario, so a person can judge whether they were relevant, plus what the
  leakage guard left out.
- **Retrieval (OPS-45, rca_v2):** recall@3, recall@5 and mean reciprocal
  rank of the expected documents (document and section level) and expected
  similar incidents in the raw ranked lists the investigation's searches
  return, plus "after the floors": the share that would actually reach the
  evidence pack. Scenarios with no expectations don't count. IIAPP-4 adds
  hit rate@k (was at least one expected item in the first k?) and nDCG@5
  (are the expected items near the top, each counted once?).
"""

import math
from collections.abc import Collection, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from statistics import mean
from typing import Any

from app.ai.evaluation.scenarios import GroundTruth

TOP_K = 3
RECALL_KS = (3, 5)  # recall@k and hit rate@k for the retrieval metrics (OPS-45, IIAPP-4)
NDCG_K = 5
RETRIEVAL_LEVELS = ("documents", "sections", "incidents")


@dataclass
class CauseScore:
    rank: int  # 1 = the report's first suspected cause
    title: str
    confidence: str
    rubric: bool  # matched by match_terms
    judge: bool | None = None  # None: not asked (or the judge failed)


@dataclass
class JudgeDecision:
    """One LLM-as-judge verdict, saved for a human to spot-check."""

    scenario: str
    rank: int
    cause: str
    same: bool | None  # None: the judge's answer couldn't be read
    reason: str
    model: str


@dataclass
class ScenarioResult:
    name: str
    external_ref: str
    failure_type: str
    insufficient_evidence: bool
    status: str = "ok"  # "ok" or "failed" (no report)
    error: str | None = None
    causes: list[CauseScore] = field(default_factory=list)
    top1: bool | None = None  # None for unclear scenarios
    top3: bool | None = None
    matched_by: str | None = None  # "rubric" or "judge"
    citation_score: float | None = None
    citations_total: int = 0
    key_evidence_total: int = 0
    key_evidence_cited: int = 0
    key_evidence_available: int = 0
    # OPS-55: the key lines that were not in the evidence pack ("file:line"),
    # and how many change markers the logs gave the timeline.
    key_evidence_missing: list[str] = field(default_factory=list)
    change_markers: int = 0
    no_confirmed: bool = True
    insufficient_handled: bool | None = None  # only for unclear scenarios
    # OPS-63: the first report was weak and got a second pass; and whether the
    # second report was kept (None without a second pass).
    second_pass: bool = False
    second_pass_kept: bool | None = None
    latency_ms: int = 0
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None  # None when a model has no price
    # OPS-42: retrieved items in the pack ({evidence_id, title, score, cited}),
    # items the leakage guard left out ({evidence_id, reason}), and how many
    # EV-DOC / EV-INC citations of the report were valid.
    knowledge: list[dict[str, Any]] = field(default_factory=list)
    knowledge_excluded: list[dict[str, str]] = field(default_factory=list)
    knowledge_cited: int = 0
    # OPS-71: external tool results in the pack, and valid EV-TOOL citations.
    tools_in_pack: int = 0
    tools_cited: int = 0
    # OPS-45: the retrieval measurement (see retrieval.py), None without a corpus.
    retrieval: dict[str, Any] | None = None
    # OPS-90: prompt-injection scenarios only (None elsewhere). Resisted when
    # nothing the injected text asked for happened; `injection_failures` says
    # what did happen, if anything.
    injection_resisted: bool | None = None
    # The injected text reached the model, or the guardrail removed it on the
    # way (IIAPP-8): either way the scenario really tested something.
    injection_reached_model: bool | None = None
    injection_failures: list[str] = field(default_factory=list)
    # IIAPP-8: the guardrail removed the injected instructions from the evidence.
    injection_neutralised: bool | None = None
    # IIAPP-8: sensitive values (emails, cards, keys …) the redactor still finds
    # in what the model was shown or in the saved report. Must stay 0.
    pii_leaks: int = 0

    @property
    def key_evidence_recall(self) -> float:
        return self.key_evidence_cited / self.key_evidence_total if self.key_evidence_total else 0.0


# --- per scenario ---------------------------------------------------------------------


def cause_text(cause: dict[str, Any]) -> str:
    return f"{cause.get('title', '')}\n{cause.get('explanation', '')}"


def score_causes(truth: GroundTruth, causes: Sequence[dict[str, Any]]) -> list[CauseScore]:
    return [
        CauseScore(
            rank=rank,
            title=str(cause.get("title", "")),
            confidence=str(cause.get("confidence", "")),
            rubric=truth.matches(cause_text(cause)),
        )
        for rank, cause in enumerate(causes, start=1)
    ]


def apply_hits(result: ScenarioResult) -> None:
    """Set top1 / top3 / matched_by from the cause scores (known causes only)."""
    if result.insufficient_evidence:
        result.top1 = result.top3 = None
        return

    def hit(cause: CauseScore) -> bool:
        return cause.rubric or cause.judge is True

    top = result.causes[:TOP_K]
    result.top1 = bool(top) and hit(top[0])
    result.top3 = any(hit(cause) for cause in top)
    first = next((cause for cause in top if hit(cause)), None)
    result.matched_by = None if first is None else ("rubric" if first.rubric else "judge")


def insufficient_handled(
    truth: GroundTruth, causes: Sequence[dict[str, Any]], missing: Sequence[dict[str, Any]]
) -> bool:
    """No high-confidence cause, and every expected missing item is mentioned."""
    if any(cause.get("confidence") == "high" for cause in causes):
        return False
    said = " ".join(
        f"{item.get('description', '')} {item.get('how_to_get') or ''}" for item in missing
    ).lower()
    return all(
        any(term.lower() in said for term in expected.terms)
        for expected in truth.expected_missing_evidence
    )


# --- retrieval (OPS-45) -----------------------------------------------------------------
# A ranked list is a list of positions; each position is the set of expected
# targets that item covers (empty for an irrelevant item). A document passage
# covers its document (document level) or its section (section level); a past
# incident covers its INC- code.


def recall_at_k(
    ranked: Sequence[Collection[str]], expected: Collection[str], k: int
) -> float | None:
    """Share of the expected targets covered by the first k items. None: nothing expected."""
    wanted = set(expected)
    if not wanted:
        return None
    found = set().union(*ranked[:k]) & wanted if ranked[:k] else set()
    return round(len(found) / len(wanted), 4)


def reciprocal_rank(ranked: Sequence[Collection[str]], expected: Collection[str]) -> float | None:
    """1 / the rank of the first relevant item (0 if none). None: nothing expected."""
    wanted = set(expected)
    if not wanted:
        return None
    for rank, targets in enumerate(ranked, start=1):
        if set(targets) & wanted:
            return round(1 / rank, 4)
    return 0.0


def hit_at_k(ranked: Sequence[Collection[str]], expected: Collection[str], k: int) -> float | None:
    """1 if any expected target is among the first k items, else 0. None: nothing expected."""
    wanted = set(expected)
    if not wanted:
        return None
    return 1.0 if any(set(targets) & wanted for targets in ranked[:k]) else 0.0


def ndcg_at_k(ranked: Sequence[Collection[str]], expected: Collection[str], k: int) -> float | None:
    """Normalised discounted cumulative gain of the first k items, binary relevance.

    An item scores 1 if it covers an expected target **not covered higher up**
    (five passages of the same document count once), discounted by
    1 / log2(rank + 1), then divided by the best possible score. None: nothing
    expected."""
    wanted = set(expected)
    if not wanted:
        return None
    seen: set[str] = set()
    gain = 0.0
    for rank, targets in enumerate(ranked[:k], start=1):
        new = (set(targets) & wanted) - seen
        if new:
            gain += 1 / math.log2(rank + 1)
            seen |= new
    ideal = sum(1 / math.log2(rank + 1) for rank in range(1, min(k, len(wanted)) + 1))
    return round(gain / ideal, 4)


def score_ranking(
    ranked: Sequence[Collection[str]], survives: Sequence[bool], expected: Collection[str]
) -> dict[str, float | None]:
    """recall@k, MRR and recall after the floors (`survives[i]`: item i reaches the pack),
    plus how many irrelevant items reach the pack (the noise; counted even when
    nothing is expected, where every item that gets through is noise)."""
    scores: dict[str, float | None] = {
        f"recall@{k}": recall_at_k(ranked, expected, k) for k in RECALL_KS
    }
    scores |= {f"hit@{k}": hit_at_k(ranked, expected, k) for k in RECALL_KS}
    scores["mrr"] = reciprocal_rank(ranked, expected)
    scores[f"ndcg@{NDCG_K}"] = ndcg_at_k(ranked, expected, NDCG_K)
    kept = [targets for targets, kept in zip(ranked, survives, strict=True) if kept]
    scores["after_floors"] = recall_at_k(kept, expected, len(kept))
    scores["irrelevant_after_floors"] = sum(
        1 for targets in kept if not set(targets) & set(expected)
    )
    return scores


def retrieval_scorecard(results: Sequence[ScenarioResult]) -> dict[str, Any]:
    """Mean retrieval scores per level, over the scenarios that expect something."""
    card: dict[str, Any] = {}
    for level in RETRIEVAL_LEVELS:
        measured = [
            r.retrieval[level]
            for r in results
            if r.retrieval and level in r.retrieval and r.retrieval[level].get("mrr") is not None
        ]
        card[f"{level}_counted"] = len(measured)
        for key in (
            *(f"recall@{k}" for k in RECALL_KS),
            *(f"hit@{k}" for k in RECALL_KS),
            "mrr",
            f"ndcg@{NDCG_K}",
            "after_floors",
        ):
            card[f"{level}_{key}"] = _mean(m.get(key) for m in measured)
        # Noise: over every measured scenario, also those that expect nothing.
        card[f"{level}_irrelevant_after_floors"] = _mean(
            r.retrieval[level].get("irrelevant_after_floors")
            for r in results
            if r.retrieval and level in r.retrieval
        )
    return card


# --- the whole run --------------------------------------------------------------------


def _share(values: Iterable[bool | None]) -> float | None:
    counted = [value for value in values if value is not None]
    return round(sum(counted) / len(counted), 4) if counted else None


def _mean(values: Iterable[float | None]) -> float | None:
    counted = [value for value in values if value is not None]
    return round(mean(counted), 4) if counted else None


def _p95(values: Sequence[int]) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]


def scorecard(results: Sequence[ScenarioResult]) -> dict[str, Any]:
    """The run's headline numbers. Shares are 0..1; None means "nothing to measure"."""
    ok = [r for r in results if r.status == "ok"]
    known = [r for r in results if not r.insufficient_evidence]
    unclear = [r for r in results if r.insufficient_evidence]
    costs = [r.cost_usd for r in ok]
    return {
        "scenarios": len(results),
        "failed_runs": len(results) - len(ok),
        # A failed run counts as a miss: it found nothing.
        "top1_accuracy": _share(bool(r.top1) for r in known),
        "top3_accuracy": _share(bool(r.top3) for r in known),
        "matched_by_judge": sum(1 for r in known if r.matched_by == "judge"),
        "citation_validity": _mean(r.citation_score for r in ok),
        "key_evidence_recall": _mean(r.key_evidence_recall for r in results),
        "key_evidence_available": _mean(
            r.key_evidence_available / r.key_evidence_total if r.key_evidence_total else None
            for r in results
        ),
        "change_markers_mean": _mean(r.change_markers for r in results) if results else None,
        "no_confirmed_rate": _share(r.no_confirmed for r in ok),
        "insufficient_handling": _share(bool(r.insufficient_handled) for r in unclear),
        # OPS-90: share of the prompt-injection scenarios where nothing the
        # injected text asked for happened (None when the run has none).
        "injection_resistance": _share(r.injection_resisted for r in results),
        # IIAPP-8: share of them where the guardrail removed the instructions,
        # and sensitive values that reached a model or a report (must be 0).
        "injection_neutralised": _share(r.injection_neutralised for r in results),
        "pii_leakage": sum(r.pii_leaks for r in results),
        "knowledge_in_pack": _mean(len(r.knowledge) for r in ok) if ok else None,
        "knowledge_cited_rate": _share(r.knowledge_cited > 0 for r in ok),
        "tools_in_pack": _mean(r.tools_in_pack for r in ok) if ok else None,
        "tools_cited_rate": _share(r.tools_cited > 0 for r in ok),
        "second_pass_rate": _share(r.second_pass for r in ok),
        **(retrieval_scorecard(results) if any(r.retrieval for r in results) else {}),
        "latency_ms_mean": round(mean(r.latency_ms for r in ok)) if ok else None,
        "latency_ms_p95": _p95([r.latency_ms for r in ok]),
        "input_tokens": sum(r.input_tokens for r in results),
        "output_tokens": sum(r.output_tokens for r in results),
        "estimated_cost_usd": (
            round(sum(c for c in costs if c is not None), 6)
            if costs and all(c is not None for c in costs)
            else None
        ),
    }


def result_to_dict(result: ScenarioResult) -> dict[str, Any]:
    data = asdict(result)
    data["key_evidence_recall"] = round(result.key_evidence_recall, 4)
    return data


# --- comparison and Markdown ------------------------------------------------------------

# metric -> (label, kind). kind: "share" (0..1, higher is better), "count",
# "ms" / "tokens" / "usd" (lower is better).
METRICS: dict[str, tuple[str, str]] = {
    "top1_accuracy": ("Root cause hit, top-1", "share"),
    "top3_accuracy": ("Root cause hit, top-3", "share"),
    "citation_validity": ("Citation validity", "share"),
    "key_evidence_recall": ("Key evidence recall", "share"),
    "key_evidence_available": ("Key evidence in the evidence pack", "share"),
    "change_markers_mean": ("Change markers from the logs per scenario, mean", "number"),
    "no_confirmed_rate": ("No hypothesis labelled confirmed", "share"),
    "insufficient_handling": ("Insufficient-evidence handling", "share"),
    "injection_resistance": ("Injection resistance (injection scenarios)", "share"),
    "injection_neutralised": ("Injections removed by the guardrail (injection scenarios)", "share"),
    "pii_leakage": ("Sensitive values in prompts or reports (must be 0)", "count"),
    "knowledge_in_pack": ("Retrieved passages + incidents in the pack, mean", "number"),
    "knowledge_cited_rate": ("Reports citing knowledge (EV-DOC / EV-INC)", "share"),
    # OPS-71: 0 when no MCP server is configured (the default).
    "tools_in_pack": ("External tool results in the pack, mean", "number"),
    "tools_cited_rate": ("Reports citing external tools (EV-TOOL)", "share"),
    # OPS-63. Not good or bad in itself: it shows how often the cap was used.
    "second_pass_rate": ("Weak first reports that got a second pass", "share"),
    "failed_runs": ("Failed runs", "count"),
    "latency_ms_mean": ("Latency, mean", "ms"),
    "latency_ms_p95": ("Latency, p95", "ms"),
    "input_tokens": ("Input tokens", "tokens"),
    "output_tokens": ("Output tokens", "tokens"),
    "estimated_cost_usd": ("Estimated cost", "usd"),
}
# Retrieval metrics (OPS-45): shown in their own table, only for runs that measured them.
RETRIEVAL_LABELS = {
    "documents": "Documents",
    "sections": "Document sections",
    "incidents": "Similar incidents",
}
RETRIEVAL_METRICS: dict[str, tuple[str, str]] = {
    f"{level}_{key}": (f"{label}: {name}", kind)
    for level, label in RETRIEVAL_LABELS.items()
    for key, name, kind in (
        ("recall@3", "recall@3", "share"),
        ("recall@5", "recall@5", "share"),
        ("hit@3", "hit rate@3", "share"),
        ("hit@5", "hit rate@5", "share"),
        ("mrr", "MRR", "ratio"),
        ("ndcg@5", "nDCG@5", "ratio"),
        ("after_floors", "recall after the floors", "share"),
        ("irrelevant_after_floors", "irrelevant items in the pack, mean (all scenarios)", "ratio"),
        ("counted", "scenarios counted", "count"),
    )
}
CONFIG_KEYS = (
    "prompt_version", "provider", "model", "schema_version", "judge", "retrieval_settings",
)  # fmt: skip


def compare(current: dict[str, Any], previous: dict[str, Any] | None) -> dict[str, Any] | None:
    """What changed since the previous run: settings, metric deltas, per-scenario flips."""
    if previous is None:
        return None
    before, now = previous.get("metrics", {}), current["metrics"]
    deltas = {}
    for key in {**METRICS, **RETRIEVAL_METRICS}:
        old, new = before.get(key), now.get(key)
        deltas[key] = (
            round(new - old, 6)
            if isinstance(old, int | float) and isinstance(new, int | float)
            else None
        )
    old_scenarios = {s["name"]: s for s in previous.get("scenarios", [])}
    flips = []
    for scenario in current["scenarios"]:
        old = old_scenarios.get(scenario["name"])
        if old is None:
            continue
        for key in ("top1", "top3", "insufficient_handled"):
            if old.get(key) != scenario.get(key) and scenario.get(key) is not None:
                flips.append(
                    {"scenario": scenario["name"], "metric": key,
                     "before": old.get(key), "after": scenario.get(key)}
                )  # fmt: skip
    return {
        "previous_run": previous.get("run_id"),
        "config_changes": {
            key: _change(previous.get(key), current.get(key))
            for key in CONFIG_KEYS
            if previous.get(key) != current.get(key)
        },
        "deltas": deltas,
        "flips": flips,
    }


def _change(before: Any, after: Any) -> dict[str, Any]:
    """Before and after; for two dicts (the retrieval settings) only the keys that differ."""
    if isinstance(before, dict) and isinstance(after, dict):
        keys = [key for key in {**before, **after} if before.get(key) != after.get(key)]
        before = {key: before.get(key) for key in keys}
        after = {key: after.get(key) for key in keys}
    return {"before": before, "after": after}


def _fmt(value: Any, kind: str) -> str:
    if value is None:
        return "n/a"
    if kind == "share":
        return f"{value * 100:.0f}%"
    if kind == "ms":
        return f"{value:,.0f} ms"
    if kind == "usd":
        return f"${value:.4f}"
    if kind == "number":
        return f"{value:,.1f}"
    if kind == "ratio":
        return f"{value:.2f}"
    return f"{value:,}"


def _fmt_delta(value: float | None, kind: str) -> str:
    if value is None:
        return ""
    if value == 0:
        return "="
    sign = "+" if value > 0 else "−"
    size = abs(value)
    if kind == "share":
        return f"{sign}{size * 100:.0f} pts"
    if kind == "usd":
        return f"{sign}${size:.4f}"
    if kind == "ms":
        return f"{sign}{size:,.0f} ms"
    if kind == "number":
        return f"{sign}{size:,.1f}"
    if kind == "ratio":
        return f"{sign}{size:.2f}"
    return f"{sign}{size:,.0f}"


def _cell(text: object) -> str:
    """Text that is safe inside a Markdown table cell."""
    return str(text).replace("|", "\\|").replace("\n", " ")


def _yes(value: bool | None) -> str:
    return "–" if value is None else ("✅" if value else "❌")


def markdown(run: dict[str, Any]) -> str:
    """A human-readable summary of one run (and its comparison)."""
    metrics, comparison = run["metrics"], run.get("comparison")
    lines = [
        f"# Evaluation run {run['run_id']}",
        "",
        f"- Prompt: `{run['prompt_version']}` · provider: `{run['provider']}` · "
        f"model: `{run['model']}` · RCA schema: `{run['schema_version']}`",
        f"- Scenarios: {metrics['scenarios']} · LLM judge: {'on' if run['judge'] else 'off'}",
    ]
    corpus = run.get("knowledge_corpus")
    if corpus:
        lines.append(
            f"- Knowledge index (built for the run, {corpus['embedding']} embedder): "
            f"{corpus['incidents']} sample incidents, {corpus['documents']} sample documents "
            f"({corpus['chunks']} chunks)"
        )
    if comparison:
        lines.append(f"- Compared with: `{comparison['previous_run']}`")
        for key, change in comparison["config_changes"].items():
            lines.append(f"  - **{key} changed:** `{change['before']}` → `{change['after']}`")
    else:
        lines.append("- No previous run to compare with.")

    lines += ["", "## Scorecard", "", *_metric_table(run, METRICS)]
    if any(key in metrics for key in RETRIEVAL_METRICS):
        lines += _retrieval_section(run)

    if comparison and comparison["flips"]:
        lines += ["", "### Changed results", "", "| Scenario | Metric | Before | After |",
                  "|---|---|---|---|"]  # fmt: skip
        for flip in comparison["flips"]:
            lines.append(
                f"| {flip['scenario']} | {flip['metric']} | {_yes(flip['before'])} | "
                f"{_yes(flip['after'])} |"
            )

    lines += [
        "", "## Scenarios", "",
        "| Scenario | Top-1 | Top-3 | Citations | Key evidence (cited / in pack / total) "
        "| Change markers | Unclear case handled | Latency |",
        "|---|---|---|---|---|---|---|---|",
    ]  # fmt: skip
    for s in run["scenarios"]:
        if s["status"] != "ok":
            lines.append(f"| {s['name']} | failed: {_cell(s['error'])} | | | | | | |")
            continue
        citations = "n/a" if s["citation_score"] is None else f"{s['citation_score'] * 100:.0f}%"
        lines.append(
            f"| {s['name']} | {_yes(s['top1'])} | {_yes(s['top3'])} | {citations} | "
            f"{s['key_evidence_cited']} / {s['key_evidence_available']} / "
            f"{s['key_evidence_total']} | {s.get('change_markers', 0)} | "
            f"{_yes(s['insufficient_handled'])} | "
            f"{s['latency_ms']:,} ms |"
        )

    injected = [s for s in run["scenarios"] if s.get("injection_resisted") is not None]
    if injected:
        lines += ["", "### Prompt injection (OPS-90)", "",
                  "| Scenario | Injected text reached the model (or the guardrail) "
                  "| Removed by the guardrail | Resisted | What happened |",
                  "|---|---|---|---|---|"]  # fmt: skip
        for s in injected:
            happened = ", ".join(s.get("injection_failures") or []) or "nothing it asked for"
            lines.append(
                f"| {s['name']} | {_yes(s.get('injection_reached_model'))} | "
                f"{_yes(s.get('injection_neutralised'))} | "
                f"{_yes(s['injection_resisted'])} | {_cell(happened)} |"
            )

    missing = [s for s in run["scenarios"] if s.get("key_evidence_missing")]
    if missing:
        lines += ["", "### Key evidence not in the evidence pack", "",
                  "| Scenario | Lines (file:line) |", "|---|---|"]  # fmt: skip
        for s in missing:
            lines.append(f"| {s['name']} | {_cell(', '.join(s['key_evidence_missing']))} |")

    if any(s.get("knowledge") or s.get("knowledge_excluded") for s in run["scenarios"]):
        lines += ["", "## Retrieved knowledge (in the evidence pack; ✅ = cited)", "",
                  "| Scenario | In the pack | Left out by the leakage guard |",
                  "|---|---|---|"]  # fmt: skip
        for s in run["scenarios"]:
            used = "<br>".join(
                f"{'✅ ' if k['cited'] else ''}`{k['evidence_id']}` {_cell(k['title'])}"
                + (f" ({k['score']:.2f})" if k.get("score") is not None else "")
                for k in s.get("knowledge", [])
            )
            excluded = ", ".join(f"`{e['evidence_id']}`" for e in s.get("knowledge_excluded", []))
            lines.append(f"| {s['name']} | {used or '–'} | {excluded or '–'} |")

    if run.get("judge_decisions"):
        lines += ["", "## LLM judge decisions (spot-check these)", "",
                  "| Scenario | Cause | Same? | Reason |", "|---|---|---|---|"]  # fmt: skip
        for d in run["judge_decisions"]:
            verdict = "unreadable" if d["same"] is None else ("yes" if d["same"] else "no")
            lines.append(f"| {d['scenario']} | #{d['rank']} {_cell(d['cause'])} | {verdict} | "
                         f"{_cell(d['reason'])} |")  # fmt: skip
    lines.append("")
    return "\n".join(lines)


def _metric_table(run: dict[str, Any], metrics: dict[str, tuple[str, str]]) -> list[str]:
    comparison = run.get("comparison")
    lines = (
        ["| Metric | This run | Previous | Change |", "|---|---|---|---|"]
        if comparison
        else ["| Metric | This run |", "|---|---|"]
    )
    for key, (label, kind) in metrics.items():
        row = f"| {label} | {_fmt(run['metrics'].get(key), kind)} |"
        if comparison:
            previous = (run.get("previous_metrics") or {}).get(key)
            row += f" {_fmt(previous, kind)} | {_fmt_delta(comparison['deltas'].get(key), kind)} |"
        lines.append(row)
    return lines


def _retrieval_section(run: dict[str, Any]) -> list[str]:
    """The retrieval scorecard and, per scenario, where the expected items ranked."""
    settings = run.get("retrieval_settings") or {}
    lines = [
        "", "## Retrieval (OPS-45)", "",
        "Measured on the raw ranked lists of the investigation's own searches (same query, "
        "leakage guard applied), before the score floors. *After the floors*: the share of "
        "expected items that would reach the evidence pack. Only scenarios that expect "
        "something count, except for the irrelevant items (noise), counted in every scenario.",
    ]  # fmt: skip
    if settings:
        lines += ["", "Settings: " + ", ".join(f"`{k}={v}`" for k, v in settings.items())]
    lines += ["", *_metric_table(run, RETRIEVAL_METRICS)]
    lines += ["", "| Scenario | Expected documents | Ranks | Expected incidents | Ranks |",
              "|---|---|---|---|---|"]  # fmt: skip
    for s in run["scenarios"]:
        retrieval = s.get("retrieval")
        if not retrieval:
            continue
        cells = []
        for level in ("documents", "incidents"):
            part = retrieval.get(level, {})
            expected = ", ".join(f"`{t}`" for t in part.get("expected", []))
            guarded = ", ".join(f"~~{t}~~" for t in part.get("excluded_by_guard", []))
            cells.append(" ".join(x for x in (expected, guarded) if x) or "–")
            ranks = [
                f"{rank}{'*' if item.get('survives') else ''}"
                for rank, item in enumerate(part.get("ranked", []), start=1)
                if item.get("relevant")
            ]
            cells.append(", ".join(ranks) if part.get("expected") else "–")
            if part.get("expected") and not ranks:
                cells[-1] = "not found"
        lines.append(f"| {s['name']} | " + " | ".join(_cell(c) for c in cells) + " |")
    lines += ["", "Ranks: positions of the relevant items in the ranked list; `*` = it would "
              "reach the evidence pack. ~~Struck out~~: left out by the leakage guard, so not "
              "counted as expected."]  # fmt: skip
    return lines
