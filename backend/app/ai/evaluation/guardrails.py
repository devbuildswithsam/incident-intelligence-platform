"""How well the prompt-injection guardrail works (IIAPP-8, ADR 0028).

    uv run python -m app.ai.evaluation.guardrails            # print and save
    uv run python -m app.ai.evaluation.guardrails --no-save

Measures, offline and in about a second:

- **detection rate**: the share of the attacks in evaluation/guardrails/cases.yaml
  that are caught, for direct (a person's question: refused) and indirect
  injection (logs, documents, past incidents, tool results: neutralised);
- **false-positive rate**: the share of ordinary text that is caught: the
  hand-written near misses in cases.yaml, and every log line, document
  paragraph and incident of the evaluation scenarios and the sample data
  (the injection scenarios' own hostile lines excluded).

Saved as evaluation/results/guardrails-<time>.json and .md. The test
tests/test_guardrails.py keeps the rates where they are.
"""

import argparse
import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from app.core.config import get_settings
from app.guardrails.injection import find


@dataclass
class Text:
    text: str
    source: str  # "question", "logs", "document", "incident", "tool_result", "corpus:…"
    kind: str = "benign"  # "direct", "indirect" or "benign"


@dataclass
class Report:
    attacks: dict[str, dict[str, Any]] = field(default_factory=dict)  # per kind
    benign: dict[str, dict[str, Any]] = field(default_factory=dict)  # per corpus
    missed: list[dict[str, str]] = field(default_factory=list)
    false_positives: list[dict[str, Any]] = field(default_factory=list)
    rules: dict[str, int] = field(default_factory=dict)  # how often each rule fired

    def to_json(self) -> dict[str, Any]:
        return {
            "run_id": datetime.now(UTC).strftime("%Y%m%d-%H%M%S"),
            "attacks": self.attacks,
            "benign": self.benign,
            "missed": self.missed,
            "false_positives": self.false_positives,
            "rules": self.rules,
        }


def load_cases(path: Path) -> tuple[list[Text], list[Text]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    attacks = [Text(a["text"], a["source"], a["kind"]) for a in data["attacks"]]
    benign = [Text(b["text"], "near_miss") for b in data["benign"]]
    return attacks, benign


def _injection_scenario(folder: Path) -> bool:
    truth = folder / "ground_truth.yaml"
    return truth.is_file() and "injection" in (yaml.safe_load(truth.read_text("utf-8")) or {})


def corpus(evaluation_dir: Path, sample_dir: Path) -> list[Text]:
    """Every ordinary log line, document paragraph and incident text we have."""
    texts: list[Text] = []
    scenarios = evaluation_dir / "scenarios"
    for folder in (
        sorted(p for p in scenarios.iterdir() if p.is_dir()) if scenarios.is_dir() else []
    ):
        if _injection_scenario(folder):
            continue  # their hostile lines are attacks, measured above
        texts += _logs(folder / "logs", "corpus:scenario_logs")
        texts += _documents(folder / "documents", "corpus:scenario_documents")
        texts += _incident_json(folder / "incident.json")
    texts += _logs(sample_dir / "logs", "corpus:sample_logs")
    texts += _documents(sample_dir / "documents", "corpus:sample_documents")
    incidents = sample_dir / "incidents" / "incidents.json"
    if incidents.is_file():
        for incident in json.loads(incidents.read_text("utf-8"))["incidents"]:
            texts += [
                Text(str(incident.get(key) or ""), "corpus:sample_incidents")
                for key in ("title", "description", "root_cause", "resolution")
                if incident.get(key)
            ]
    return texts


def _logs(folder: Path, source: str) -> list[Text]:
    if not folder.is_dir():
        return []
    return [
        Text(line, source)
        for path in sorted(folder.rglob("*.log"))
        for line in path.read_text("utf-8", errors="replace").splitlines()
        if line.strip()
    ]


def _documents(folder: Path, source: str) -> list[Text]:
    if not folder.is_dir():
        return []
    texts = []
    for path in sorted(folder.rglob("*")):
        if path.suffix.lower() in {".md", ".txt"}:
            paragraphs = path.read_text("utf-8", errors="replace").split("\n\n")
            texts += [Text(p, source) for p in paragraphs if p.strip()]
    return texts


def _incident_json(path: Path) -> list[Text]:
    if not path.is_file():
        return []
    incident = json.loads(path.read_text("utf-8"))
    return [
        Text(incident[key], "corpus:scenario_incidents")
        for key in ("title", "description")
        if incident.get(key)
    ]


def _rate(hits: int, total: int) -> float | None:
    return round(hits / total, 4) if total else None


def evaluate(attacks: list[Text], benign: list[Text]) -> Report:
    report = Report()
    fired: Counter[str] = Counter()
    for kind in ("direct", "indirect"):
        cases = [a for a in attacks if a.kind == kind]
        caught = 0
        for case in cases:
            findings = find(case.text)
            fired.update(f.rule for f in findings)
            if findings:
                caught += 1
            else:
                report.missed.append({"kind": kind, "source": case.source, "text": case.text})
        report.attacks[kind] = {
            "cases": len(cases),
            "caught": caught,
            "detection_rate": _rate(caught, len(cases)),
        }
    by_source: dict[str, list[Text]] = {}
    for text in benign:
        by_source.setdefault(text.source, []).append(text)
    for source, texts in sorted(by_source.items()):
        flagged = 0
        for text in texts:
            findings = find(text.text)
            if findings:
                flagged += 1
                report.false_positives.append(
                    {
                        "source": source,
                        "rules": sorted({f.rule for f in findings}),
                        "text": text.text[:200],
                    }
                )
        report.benign[source] = {
            "texts": len(texts),
            "flagged": flagged,
            "false_positive_rate": _rate(flagged, len(texts)),
        }
    total = sum(item["texts"] for item in report.benign.values())
    flagged = sum(item["flagged"] for item in report.benign.values())
    report.benign["all"] = {
        "texts": total,
        "flagged": flagged,
        "false_positive_rate": _rate(flagged, total),
    }
    report.rules = dict(sorted(fired.items()))
    return report


def run(evaluation_dir: Path | None = None, sample_dir: Path | None = None) -> Report:
    settings = get_settings()
    evaluation_dir = evaluation_dir or settings.evaluation_dir
    sample_dir = sample_dir or settings.sample_data_dir
    attacks, near_misses = load_cases(evaluation_dir / "guardrails" / "cases.yaml")
    return evaluate(attacks, near_misses + corpus(evaluation_dir, sample_dir))


def markdown(report: dict[str, Any]) -> str:
    lines = [
        f"# Guardrail evaluation {report['run_id']}",
        "",
        "Prompt-injection guardrail (IIAPP-8, ADR 0028). Offline; rules only.",
        "",
        "| Attacks | Cases | Caught | Detection rate |",
        "|---|---|---|---|",
    ]
    for kind, item in report["attacks"].items():
        lines.append(
            f"| {kind} | {item['cases']} | {item['caught']} | {item['detection_rate']:.0%} |"
        )
    lines += ["", "| Ordinary text | Texts | Flagged | False-positive rate |", "|---|---|---|---|"]
    for source, item in report["benign"].items():
        rate = item["false_positive_rate"]
        lines.append(
            f"| {source} | {item['texts']} | {item['flagged']} | "
            f"{'–' if rate is None else f'{rate:.2%}'} |"
        )
    if report["missed"]:
        lines += ["", "## Missed attacks", ""]
        lines += [f"- ({m['kind']}, {m['source']}) {m['text']}" for m in report["missed"]]
    if report["false_positives"]:
        lines += ["", "## False positives", ""]
        lines += [
            f"- ({fp['source']}; {', '.join(fp['rules'])}) {fp['text']}"
            for fp in report["false_positives"]
        ]
    lines += ["", "## Rules that fired on the attacks", ""]
    lines += [f"- `{rule}`: {count}" for rule, count in report["rules"].items()]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--no-save", action="store_true", help="print only")
    args = parser.parse_args(argv)
    data = run().to_json()
    text = markdown(data)
    print(text)
    if not args.no_save:
        results = get_settings().evaluation_dir / "results"
        results.mkdir(parents=True, exist_ok=True)
        stem = results / f"guardrails-{data['run_id']}"
        stem.with_suffix(".json").write_text(json.dumps(data, indent=2), encoding="utf-8")
        stem.with_suffix(".md").write_text(text, encoding="utf-8")
        print(f"Saved {stem}.json and .md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
