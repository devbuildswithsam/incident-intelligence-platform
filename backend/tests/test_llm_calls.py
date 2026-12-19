"""Every LLM call is recorded in llm_calls (OPS-26)."""

from contextlib import nullcontext
from dataclasses import replace
from decimal import Decimal

import pytest
from langchain_core.messages import HumanMessage
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.errors import LLMRateLimited
from app.ai.llm import MockLlm, StructuredRequest
from app.ai.rca_schema import RcaReport
from app.core.config import LlmPrice
from app.models.investigation import Investigation
from app.models.job import Job
from app.models.llm_call import LlmCall, LlmCallStatus
from app.scripts import try_llm
from app.services.llm_service import CallContext, LlmService, estimate_cost
from tests.test_incident_model import make_incident

REQUEST = StructuredRequest([HumanMessage("Evidence: EV-LOG-1:2")], RcaReport)
CONTEXT = CallContext(purpose="rca", prompt_version="rca-v1")
PRICES = {"mock-rca-1": LlmPrice(input=0.5, output=1.5)}


class FailingProvider:
    name = "api.example.test"
    model = "test-model"

    def generate_structured(self, request, config=None):
        error = LLMRateLimited("api.example.test rate limit reached (HTTP 429).")
        error.attempts = 3
        raise error


def calls(db_session: Session) -> list[LlmCall]:
    return list(db_session.scalars(select(LlmCall).order_by(LlmCall.id)))


# --- Cost --------------------------------------------------------------------------------


def test_cost_is_estimated_from_the_price_table():
    # 1,000,000 input tokens at 0.5 + 200,000 output tokens at 1.5 = 0.5 + 0.3
    assert estimate_cost(PRICES, "mock-rca-1", 1_000_000, 200_000) == Decimal("0.800000")
    assert estimate_cost(PRICES, "mock-rca-1", 1234, None) == Decimal("0.000617")


def test_unknown_models_have_no_cost_estimate():
    assert estimate_cost(PRICES, "other-model", 1000, 1000) is None


# --- Recording ---------------------------------------------------------------------------


@pytest.mark.usefixtures("require_database")
def test_a_successful_call_is_recorded(db_session):
    incident = make_incident()
    job = Job(type="demo", payload={})
    db_session.add_all([incident, job])
    db_session.flush()
    investigation = Investigation(
        incident_id=incident.id, job_id=job.id, created_by="test", prompt_version="rca-v1"
    )
    db_session.add(investigation)
    db_session.flush()
    service = LlmService(db_session, MockLlm(), prices=PRICES)
    context = replace(CONTEXT, investigation_id=investigation.id, job_id=job.id)

    response = service.generate_structured(REQUEST, context)

    [call] = calls(db_session)
    assert call.status == LlmCallStatus.OK
    assert (call.provider, call.model, call.purpose, call.prompt_version) == (
        "mock",
        "mock-rca-1",
        "rca",
        "rca-v1",
    )
    assert (call.input_tokens, call.output_tokens) == (
        response.input_tokens,
        response.output_tokens,
    )
    assert call.estimated_cost_usd == estimate_cost(
        PRICES, "mock-rca-1", response.input_tokens, response.output_tokens
    )
    assert (call.investigation_id, call.job_id, call.attempts) == (investigation.id, job.id, 1)
    assert call.latency_ms >= 0
    assert call.error_kind is None and call.error_message is None
    assert call.created_at is not None


@pytest.mark.usefixtures("require_database")
def test_a_failed_call_is_recorded_and_the_error_raised(db_session):
    service = LlmService(db_session, FailingProvider(), prices={})

    with pytest.raises(LLMRateLimited):
        service.generate_structured(REQUEST, CONTEXT)

    [call] = calls(db_session)
    assert call.status == LlmCallStatus.ERROR
    assert (call.provider, call.model) == ("api.example.test", "test-model")
    assert call.error_kind == "rate_limited"
    assert "HTTP 429" in call.error_message
    assert call.attempts == 3
    assert call.input_tokens is None and call.estimated_cost_usd is None


# --- The try script ------------------------------------------------------------------------


def test_try_script_works_with_the_mock_without_a_database(capsys):
    assert try_llm.run(MockLlm(), record=False) == 0

    output = capsys.readouterr().out
    assert "Provider: mock" in output
    assert "Valid RCA report" in output
    assert "EV-GRP-1-3f2a9c01b4de" in output


@pytest.mark.usefixtures("require_database")
def test_try_script_records_its_call(db_session, monkeypatch, capsys):
    monkeypatch.setattr(try_llm, "get_sessionmaker", lambda: lambda: nullcontext(db_session))

    assert try_llm.run(MockLlm(), record=True) == 0

    [call] = calls(db_session)
    assert call.purpose == "connection_check"


def test_try_script_reports_an_invalid_answer(capsys):
    assert try_llm.run(MockLlm(responder=lambda request: '{"x": 1}'), record=False) == 1
    assert "not a valid RCA report" in capsys.readouterr().out


def test_try_script_reports_a_failed_call(capsys):
    assert try_llm.run(FailingProvider(), record=False) == 1
    assert "Call failed (rate_limited, 3 attempt(s))" in capsys.readouterr().out
