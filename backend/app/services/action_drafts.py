"""Drafting a work note and a Jira defect from an RCA report (OPS-31).

Plain templates over the validated report: no second LLM call. The report
was made from redacted evidence, so the drafts contain no raw log data.
Every draft says clearly that it's AI-made and that causes are suspected,
not confirmed. An engineer edits and approves it before anything is sent.
"""

from typing import Any

from app.models.incident import Incident
from app.models.investigation import Investigation

MAX_ITEMS = 5


def _cited(item: dict[str, Any]) -> str:
    ids = item.get("evidence_ids") or []
    return f" [{', '.join(ids)}]" if ids else ""


def _causes(report: dict[str, Any]) -> list[str]:
    return [
        f"- {c['title']} (suspected, confidence {c['confidence']}){_cited(c)}"
        for c in report.get("suspected_causes", [])[:MAX_ITEMS]
    ]


def _checks(report: dict[str, Any]) -> list[str]:
    return [f"- {c['action']}{_cited(c)}" for c in report.get("recommended_checks", [])[:MAX_ITEMS]]


def _footer(investigation: Investigation) -> str:
    return (
        f"Drafted by Incident Intelligence from investigation {investigation.id} "
        f"(prompt {investigation.prompt_version}, model {investigation.model}). "
        "Review before sending."
    )


def work_note(incident: Incident, investigation: Investigation, report: dict[str, Any]) -> dict:
    lines = ["Incident Intelligence analysis (draft — causes are suspected, not confirmed)", ""]
    lines += [f"Summary: {report['summary']}", ""]
    if causes := _causes(report):
        lines += ["Suspected causes:", *causes, ""]
    if checks := _checks(report):
        lines += ["Next checks:", *checks, ""]
    missing = [f"- {m['description']}" for m in report.get("missing_evidence", [])[:MAX_ITEMS]]
    if missing:
        lines += ["Missing evidence:", *missing, ""]
    lines.append(_footer(investigation))
    return {"text": "\n".join(lines)[:10_000]}


def jira_defect(incident: Incident, investigation: Investigation, report: dict[str, Any]) -> dict:
    causes = report.get("suspected_causes", [])
    headline = causes[0]["title"] if causes else incident.title
    summary = f"[{incident.external_ref}] {headline}"[:255]
    findings = [f"- {f['statement']}{_cited(f)}" for f in report.get("findings", [])[:MAX_ITEMS]]
    parts = [
        f"Incident: {incident.external_ref} — {incident.title}",
        "",
        "Summary:",
        report["summary"],
        "",
    ]
    if findings:
        parts += ["Findings:", *findings, ""]
    if causes:
        parts += ["Suspected causes (not confirmed):", *_causes(report), ""]
    if checks := _checks(report):
        parts += ["Suggested checks:", *checks, ""]
    parts.append(_footer(investigation))
    return {
        "summary": summary,
        "description": "\n".join(parts)[:30_000],
        "priority": str(incident.priority.value) if incident.priority else None,
        "labels": ["incident-intelligence", "ai-draft"],
    }
