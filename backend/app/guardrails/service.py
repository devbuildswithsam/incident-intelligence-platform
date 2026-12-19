"""The guardrails at work (IIAPP-8, ADR 0028): refuse, neutralise, redact,
limit, and audit every block so the engineer sees what happened and why.

Audit events:

- `guardrail.blocked`: a person's input was refused (direct injection)
- `guardrail.neutralised`: instructions were removed from evidence (indirect)
- `guardrail.output_redacted`: a model answer held unredacted data
- `guardrail.rate_limited`: a user went over AI_RATE_LIMIT_PER_MINUTE
"""

from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import RequestRejected
from app.core.permissions import current_principal
from app.guardrails.injection import Finding, check_input, neutralise
from app.guardrails.output import check_output
from app.guardrails.rate_limit import ai_limiter
from app.services.audit_service import AuditService

ENTITY = "guardrail"


def _audit(session: Session, action: str, entity_type: str, entity_id: Any, **after: Any) -> None:
    AuditService(session).record(
        action=action, entity_type=entity_type, entity_id=entity_id, after=after
    )


def refuse_injection(session: Session, text: str, what: str) -> None:
    """Refuse a person's input that tries to instruct the AI (422, audited)."""
    findings = check_input(text)
    if not findings:
        return
    first = findings[0]
    _audit(
        session,
        "guardrail.blocked",
        ENTITY,
        what,
        findings=[finding.to_json() for finding in findings],
    )
    session.commit()
    raise RequestRejected(
        422,
        f"Blocked by the prompt-injection guardrail: your {what} {first.reason} "
        f'("{first.excerpt}"). Ask about the incident or the documents instead.',
    )


def limit_ai_use(session: Session, what: str) -> None:
    """At most AI_RATE_LIMIT_PER_MINUTE AI requests per signed-in user (429)."""
    limit = get_settings().ai_rate_limit_per_minute
    principal = current_principal()
    if principal is None or limit == 0:
        return
    wait = ai_limiter.hit(principal.name, limit)
    if wait is None:
        return
    _audit(session, "guardrail.rate_limited", ENTITY, what, limit_per_minute=limit)
    session.commit()
    raise RequestRejected(
        429,
        f"Too many AI requests: at most {limit} a minute (AI_RATE_LIMIT_PER_MINUTE). "
        f"Try again in {int(wait)} seconds.",
    )


def record(findings: list[Finding], source: str, action: str) -> list[dict[str, str]]:
    """Findings as saved on an investigation and shown to the engineer."""
    return [{**finding.to_json(), "source": source, "action": action} for finding in findings]


class GuardrailLog:
    """Collects one investigation's (or one question's) guardrail events."""

    def __init__(self, entries: list[dict[str, str]] | None = None) -> None:
        self.entries: list[dict[str, str]] = list(entries or [])

    def neutralise(self, text: str, source: str) -> str:
        result = neutralise(text)
        self.entries += record(result.findings, source, "neutralised")
        return result.text

    def check_output(self, value: Any, source: str) -> Any:
        result = check_output(value)
        self.entries += [
            {
                "rule": f"unredacted_{kind}",
                "reason": f"the answer held {count} unredacted {kind} value(s)",
                "excerpt": "",
                "source": source,
                "action": "redacted",
            }
            for kind, count in sorted(result.found.items())
        ]
        return result.value

    def audit(self, session: Session, entity_type: str, entity_id: Any, since: int = 0) -> None:
        """One audit event per kind of action, for the entries added after `since`."""
        new = self.entries[since:]
        for action, event in (
            ("neutralised", "guardrail.neutralised"),
            ("redacted", "guardrail.output_redacted"),
        ):
            entries = [entry for entry in new if entry["action"] == action]
            if entries:
                _audit(session, event, entity_type, entity_id, findings=entries)
