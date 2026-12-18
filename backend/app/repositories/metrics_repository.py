"""Totals for /api/metrics, read from the tables that already record the work (OPS-91)."""

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.job import Job
from app.models.llm_call import LlmCall
from app.models.mcp_tool_call import McpToolCall


class MetricsRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def jobs_by_type_and_status(self) -> list[tuple[str, str, int]]:
        rows = self.session.execute(
            select(Job.type, Job.status, func.count()).group_by(Job.type, Job.status)
        ).all()
        return [(job_type, str(status.value), count) for job_type, status, count in rows]

    def llm_calls(self) -> list[tuple[str, str, str, int, int, int, Decimal]]:
        """(provider, model, status, calls, input tokens, output tokens, cost in USD)."""
        rows = self.session.execute(
            select(
                LlmCall.provider,
                LlmCall.model,
                LlmCall.status,
                func.count(),
                func.coalesce(func.sum(LlmCall.input_tokens), 0),
                func.coalesce(func.sum(LlmCall.output_tokens), 0),
                func.coalesce(func.sum(LlmCall.estimated_cost_usd), 0),
            ).group_by(LlmCall.provider, LlmCall.model, LlmCall.status)
        ).all()
        return [
            (provider, model, str(status.value), calls, int(tokens_in), int(tokens_out), cost)
            for provider, model, status, calls, tokens_in, tokens_out, cost in rows
        ]

    def external_calls(self) -> list[tuple[str, str, str, int]]:
        """(transport "mcp" or "rest", server or integration, status, calls)."""
        rows = self.session.execute(
            select(
                McpToolCall.transport, McpToolCall.server, McpToolCall.status, func.count()
            ).group_by(McpToolCall.transport, McpToolCall.server, McpToolCall.status)
        ).all()
        return [(transport, server, str(status.value), n) for transport, server, status, n in rows]
