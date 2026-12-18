"""The /api/metrics page in Prometheus text format (OPS-91).

Request counts and latency come from this process's memory
(app.core.metrics); jobs, LLM calls and tool calls are counted in the
database, so they are the same whichever API process is scraped and they
survive restarts. The jobs and LLM numbers include the worker's work.
"""

from sqlalchemy.orm import Session

from app import __version__
from app.core.metrics import REQUESTS, header, render, sample
from app.models.job import JobStatus
from app.repositories.metrics_repository import MetricsRepository


class MetricsService:
    def __init__(self, session: Session) -> None:
        self.repo = MetricsRepository(session)

    def page(self) -> str:
        return render(
            [
                header("opspilot_info", "gauge", "The running OpsPilot version (always 1).")
                + [sample("opspilot_info", (("version", __version__),), 1)],
                REQUESTS.lines(),
                self._jobs(),
                self._llm(),
                self._external(),
            ]
        )

    def _jobs(self) -> list[str]:
        rows = self.repo.jobs_by_type_and_status()
        out = header(
            "opspilot_jobs", "gauge", "Background jobs in the database, by type and status."
        )
        out += [
            sample("opspilot_jobs", (("type", t), ("status", s)), n) for t, s, n in sorted(rows)
        ]
        queued = sum(n for _, status, n in rows if status == JobStatus.QUEUED.value)
        out += header("opspilot_job_queue_length", "gauge", "Jobs waiting for a worker.")
        out.append(sample("opspilot_job_queue_length", (), queued))
        return out

    def _llm(self) -> list[str]:
        rows = sorted(self.repo.llm_calls())
        calls = header(
            "opspilot_llm_calls_total", "counter", "LLM calls, by provider, model, status."
        )
        tokens = header("opspilot_llm_tokens_total", "counter", "LLM tokens, input and output.")
        cost = header(
            "opspilot_llm_cost_usd_total", "counter", "Estimated LLM cost in USD (LLM_PRICES)."
        )
        for provider, model, status, count, tokens_in, tokens_out, usd in rows:
            base = (("provider", provider), ("model", model))
            calls.append(sample("opspilot_llm_calls_total", (*base, ("status", status)), count))
            tokens.append(
                sample(
                    "opspilot_llm_tokens_total",
                    (*base, ("status", status), ("kind", "input")),
                    tokens_in,
                )
            )
            tokens.append(
                sample(
                    "opspilot_llm_tokens_total",
                    (*base, ("status", status), ("kind", "output")),
                    tokens_out,
                )
            )
            cost.append(
                sample("opspilot_llm_cost_usd_total", (*base, ("status", status)), float(usd))
            )
        return calls + tokens + cost

    def _external(self) -> list[str]:
        name = "opspilot_external_calls_total"
        out = header(name, "counter", "Calls to MCP servers and integrations, by status.")
        for transport, server, status, count in sorted(self.repo.external_calls()):
            labels = (("transport", transport), ("server", server), ("status", status))
            out.append(sample(name, labels, count))
        return out
