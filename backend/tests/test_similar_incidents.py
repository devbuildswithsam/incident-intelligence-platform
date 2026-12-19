"""Tests for similar incidents and validated resolutions (OPS-41).

The unit tests need nothing. The database tests seed the fictional sample
incidents (with their confirmed causes and validated resolutions), embed them
with the mock embedder and call the API, so every score is deterministic and
no network or model is needed. Every change is rolled back.
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.embeddings import MockEmbeddingProvider
from app.ai.embeddings.keywords import keyword_text
from app.ai.embeddings.sparse import encode_document
from app.ai.errors import LLMUnavailable
from app.api.logs import get_log_file_service
from app.core.config import get_settings
from app.evidence.ids import (
    IncidentEvidence,
    InvalidEvidenceId,
    find_evidence_ids,
    incident_evidence_id,
    parse_evidence_id,
)
from app.evidence.incident_profile import (
    ErrorTemplateFact,
    IncidentProfileFacts,
    build_incident_profile,
)
from app.models.incident import Incident
from app.models.job import Job, JobStatus
from app.models.knowledge import EmbeddingConfig, KnowledgeChunk
from app.models.llm_call import LlmCall
from app.models.root_cause import RootCause, RootCauseSource, RootCauseStatus
from app.preprocessing.redaction import Redactor
from app.repositories.knowledge_repository import KnowledgeRepository
from app.services.incident_index_service import JOB_TYPE, IncidentIndexService
from app.services.knowledge_index_service import KnowledgeIndexService
from app.services.log_file_service import LogFileService
from app.services.sample_data_service import SampleDataService, load_sample_file
from app.services.similar_incident_service import NO_MATCHES, NOT_INDEXED, REINDEXING

SAMPLE_DATA = get_settings().sample_data_dir
SAMPLE_FILE = SAMPLE_DATA / "incidents" / "incidents.json"

FACTS = IncidentProfileFacts(
    title="Payment gateway timeouts during evening peak",
    affected_system="Payment gateway",
    category="application",
    description="Card payments timed out. Contact ops.lead@abc-tech.example for details.",
    top_errors=[
        ErrorTemplateFact("Connection is not available, request timed out after <*>ms", "pgw")
    ],
    root_cause_title="Database connection pool exhausted",
    root_cause_description="All 20 connections were busy.",
    resolution="Increased the pool from 20 to 50.",
)


# --- Unit: the incident profile --------------------------------------------------------------


def test_the_profile_holds_what_went_wrong_and_how_it_was_fixed():
    profile = build_incident_profile(FACTS, Redactor())

    assert profile.text.splitlines() == [
        "Payment gateway timeouts during evening peak",
        "System: Payment gateway (application)",
        "Card payments timed out. Contact <EMAIL_1> for details.",
        "Top errors:",
        "- Connection is not available, request timed out after <*>ms (pgw)",
        "Confirmed root cause: Database connection pool exhausted. All 20 connections were busy.",
        "Validated resolution: Increased the pool from 20 to 50.",
    ]
    assert profile.redactions == {"email": 1}
    assert "abc-tech.example" not in profile.text + profile.embedding_text


def test_the_embedded_text_has_no_labels_or_filler_words():
    profile = build_incident_profile(FACTS, Redactor())

    assert profile.embedding_text.startswith(
        "payment gateway timeouts evening peak payment gateway application card payments"
    )
    for word in ("system", "confirmed", "validated", "the", "was"):
        assert f" {word} " not in f" {profile.embedding_text} "
    assert " email " in profile.embedding_text  # from the placeholder, never the address
    assert keyword_text("The pool WAS exhausted, twice") == "pool exhausted twice"


def test_the_profile_is_deterministic_and_its_hash_follows_the_content():
    same = build_incident_profile(FACTS, Redactor())
    again = build_incident_profile(FACTS, Redactor())
    other = build_incident_profile(
        IncidentProfileFacts(**{**FACTS.__dict__, "resolution": "Restarted the gateway."}),
        Redactor(),
    )

    assert same == again
    assert other.content_hash != same.content_hash
    assert len(same.content_hash) == 64


def test_the_profile_is_clipped_to_one_small_chunk():
    long = IncidentProfileFacts(
        title="Long one",
        affected_system="X",
        category="other",
        description="word " * 5000,
        top_errors=[ErrorTemplateFact(f"error {n} " * 100) for n in range(20)],
        resolution="fix " * 2000,
    )

    profile = build_incident_profile(long, Redactor())

    assert len(profile.text) < 4000
    assert profile.text.count("\n- ") == 5  # top 5 error templates only
    assert "…" in profile.text


def test_status_priority_and_code_are_not_in_the_profile():
    profile = build_incident_profile(IncidentProfileFacts("Disk full", "rpt-db-02", "database"))

    assert profile.text == "Disk full\nSystem: rpt-db-02 (database)"


# --- Unit: EV-INC evidence IDs ---------------------------------------------------------------


def test_incident_evidence_ids_round_trip():
    assert incident_evidence_id("INC-10011") == "EV-INC-10011"
    assert parse_evidence_id("EV-INC-10011") == IncidentEvidence(10011)
    assert IncidentEvidence(10011).external_ref == "INC-10011"
    assert find_evidence_ids("Like INC-10011 [EV-INC-10011], see EV-DOC-7#c4.") == [
        "EV-INC-10011",
        "EV-DOC-7#c4",
    ]
    for bad in ("EV-INC-010011", "EV-INC-", "EV-INC-12a"):
        with pytest.raises(InvalidEvidenceId):
            parse_evidence_id(bad)
    with pytest.raises(InvalidEvidenceId):
        incident_evidence_id("CHG-12")


# --- Database: fixtures -----------------------------------------------------------------------


@pytest.fixture
def auto_embed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Queue embed_incident jobs on changes (off for the other test files)."""
    monkeypatch.setattr(get_settings(), "similar_incidents_auto_embed", True)


@pytest.fixture
def api(client: TestClient, db_session: Session, tmp_path: Path) -> TestClient:
    client.app.dependency_overrides[get_log_file_service] = lambda: LogFileService(  # type: ignore[attr-defined]
        db_session, tmp_path / "uploads", 2_000_000
    )
    return client


def by_ref(db_session: Session, ref: str) -> Incident:
    return db_session.scalars(select(Incident).where(Incident.external_ref == ref)).one()


def upload_sample_logs(api: TestClient, incident_id: int, ref: str) -> None:
    for path in sorted((SAMPLE_DATA / "logs" / ref).iterdir()):
        response = api.post(
            f"/api/incidents/{incident_id}/logs",
            files={"file": (path.name, path.read_bytes(), "text/plain")},
        )
        assert response.status_code == 201, response.text
        assert response.json()["status"] == "parsed"


@pytest.fixture
def seeded(db_session: Session) -> dict[str, int]:
    """The 15 sample incidents, with their causes and resolutions, embedded (backfill)."""
    SampleDataService(db_session).seed_incidents(load_sample_file(SAMPLE_FILE))
    embedded, unchanged = IncidentIndexService(db_session).embed_all()
    assert (embedded, unchanged) == (15, 0)
    return {ref: by_ref(db_session, ref).id for ref in ("INC-10011", "INC-10017", "INC-10025")}


def similar(api: TestClient, incident_id: int, **params) -> dict:
    response = api.get(f"/api/incidents/{incident_id}/similar", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def calls(db_session: Session, purpose: str) -> list[LlmCall]:
    return list(db_session.scalars(select(LlmCall).where(LlmCall.purpose == purpose)))


def embed_jobs(db_session: Session, incident_id: int) -> list[Job]:
    query = select(Job).where(Job.type == JOB_TYPE, Job.incident_id == incident_id)
    return list(db_session.scalars(query.order_by(Job.id)))


def stored(db_session: Session, incident_id: int) -> KnowledgeChunk | None:
    config = KnowledgeIndexService(db_session).current_config()
    return IncidentIndexService(db_session).stored_chunk(config, incident_id)


# --- Database: the done-when check ----------------------------------------------------------


@pytest.mark.usefixtures("require_database")
def test_the_past_pos_timeout_incident_with_a_resolution_ranks_first(api, seeded, db_session):
    """Done when: for the seeded POS timeout incident (INC-10025), a past timeout
    incident with a validated resolution (INC-10011) ranks near the top."""
    body = similar(api, seeded["INC-10025"])

    assert body["status"] == "ok" and body["message"] is None
    assert body["key"] == "INC-10025" and body["embedded_now"] is False
    keys = [item["key"] for item in body["results"]]
    assert "INC-10025" not in keys  # never itself
    best = body["results"][0]
    assert best["key"] == "INC-10011"
    assert best["evidence_id"] == "EV-INC-10011"
    assert best["has_validated_resolution"] is True
    assert best["resolution_summary"].startswith("Increased the payment-gateway database")
    assert best["confirmed_root_cause"] == "Payment gateway database connection pool exhausted"
    assert best["resolution_boost"] == get_settings().similar_incidents_resolution_boost
    assert best["score"] == pytest.approx(best["similarity"] + best["resolution_boost"])
    scores = [item["score"] for item in body["results"]]
    assert scores == sorted(scores, reverse=True)
    assert len(body["results"]) <= body["top_k"] == 5
    assert all(item["similarity"] >= body["min_score"] for item in body["results"])


@pytest.mark.usefixtures("require_database")
def test_with_their_logs_uploaded_the_two_timeout_incidents_still_match(
    api, seeded, db_session, auto_embed
):
    """The error templates join the profiles (re-embedded by the jobs the
    uploads queue), and INC-10011 stays the best match."""
    for ref in ("INC-10025", "INC-10011"):
        upload_sample_logs(api, seeded[ref], ref)

    assert "Top errors:" in stored(db_session, seeded["INC-10025"]).text
    body = similar(api, seeded["INC-10025"])

    assert body["embedded_now"] is False  # the job already embedded the new profile
    assert body["results"][0]["key"] == "INC-10011"


@pytest.mark.usefixtures("require_database")
def test_the_resolution_boost_can_reorder_and_can_be_turned_off(
    api, seeded, db_session, monkeypatch
):
    monkeypatch.setattr(get_settings(), "similar_incidents_resolution_boost", 0.0)
    plain = similar(api, seeded["INC-10025"], top_k=10)
    monkeypatch.setattr(get_settings(), "similar_incidents_resolution_boost", 0.5)
    boosted = similar(api, seeded["INC-10025"], top_k=10)

    assert all(item["score"] == item["similarity"] for item in plain["results"])
    order = [(item["has_validated_resolution"], item["key"]) for item in boosted["results"]]
    flags = [resolved for resolved, _ in order]
    assert flags == sorted(flags, reverse=True)  # a big boost puts every resolved one first
    assert [i["key"] for i in plain["results"]] != [i["key"] for i in boosted["results"]]


@pytest.mark.usefixtures("require_database")
def test_a_high_minimum_score_leaves_no_matches(api, seeded, monkeypatch):
    monkeypatch.setattr(get_settings(), "similar_incidents_min_score", 0.99)

    body = similar(api, seeded["INC-10025"])

    assert body["status"] == "no_matches" and body["results"] == []
    assert body["message"] == NO_MATCHES


@pytest.mark.usefixtures("require_database")
def test_nothing_indexed_yet(api, db_session):
    incident = api.post(
        "/api/incidents", json={"title": "Lonely", "priority": "P3", "affected_system": "X"}
    ).json()

    body = similar(api, incident["id"])

    assert body["status"] == "no_matches" and body["message"] == NOT_INDEXED
    assert body["results"] == []


@pytest.mark.usefixtures("require_database")
def test_unknown_incidents_and_bad_parameters(api):
    assert api.get("/api/incidents/999999/similar").status_code == 404
    assert api.get("/api/incidents/1/similar", params={"top_k": 0}).status_code == 422
    assert api.get("/api/incidents/1/similar", params={"top_k": 21}).status_code == 422


@pytest.mark.usefixtures("require_database")
def test_only_the_active_configuration_is_searched(api, seeded, db_session):
    active = KnowledgeRepository(db_session).active_config()
    other = KnowledgeRepository(db_session).add_config(
        EmbeddingConfig(
            fingerprint="1" * 16,
            provider="mock",
            model="mock-hash",
            model_version="other",
            dimension=active.dimension,
            chunking_version="x",
        )
    )
    # A perfect match for INC-10025, but made by another configuration.
    profile = IncidentIndexService(db_session).profile(by_ref(db_session, "INC-10025"))
    repository = KnowledgeRepository(db_session)
    repository.create_collection(other)
    row = KnowledgeChunk(
        embedding_config_id=other.id,
        source_type="incident",
        source_id=seeded["INC-10017"],
        chunk_index=0,
        char_start=0,
        char_end=1,
        text="copy",
    )
    repository.add_chunks([row])
    db_session.flush()
    vector = MockEmbeddingProvider(active.dimension).vector(profile.embedding_text)
    repository.store_vectors(other, [row], [vector], [encode_document("copy")], {})
    db_session.flush()

    body = similar(api, seeded["INC-10025"])

    assert body["embedding_config"]["id"] == active.id
    assert all(item["similarity"] < 0.99 for item in body["results"])


@pytest.mark.usefixtures("require_database")
def test_a_stale_profile_is_embedded_for_the_request(api, seeded, db_session):
    incident = db_session.get(Incident, seeded["INC-10025"])
    incident.description += " Store 114 is also affected."  # no job: auto-embed is off
    db_session.flush()

    body = similar(api, seeded["INC-10025"])

    assert body["embedded_now"] is True and "Store 114" in body["profile"]
    [call] = calls(db_session, "similar_incidents_query")
    assert call.provider == "mock"


@pytest.mark.usefixtures("require_database")
def test_reindexing_when_the_old_embedder_is_gone(api, seeded, db_session, monkeypatch):
    def unreachable(self, config):
        raise LLMUnavailable("old-host.example can't be reached")

    incident = db_session.get(Incident, seeded["INC-10025"])
    incident.title = "POS card transactions time out"  # stale: must be embedded now
    db_session.flush()
    monkeypatch.setattr(get_settings(), "chunk_size_chars", 800)  # a rebuild is pending
    monkeypatch.setattr(KnowledgeIndexService, "provider_for", unreachable)

    body = similar(api, seeded["INC-10025"])

    assert body["status"] == "reindexing" and body["message"] == REINDEXING
    assert body["results"] == []


@pytest.mark.usefixtures("require_database")
def test_an_unreachable_embedder_without_a_rebuild_gives_503(api, seeded, db_session, monkeypatch):
    def unreachable(self, config):
        raise LLMUnavailable("localhost can't be reached")

    db_session.get(Incident, seeded["INC-10025"]).title = "POS card transactions time out"
    db_session.flush()
    monkeypatch.setattr(KnowledgeIndexService, "provider_for", unreachable)

    response = api.get(f"/api/incidents/{seeded['INC-10025']}/similar")

    assert response.status_code == 503
    assert "localhost can't be reached" in response.json()["detail"]


# --- Database: re-embedding when the incident changes -----------------------------------------


@pytest.mark.usefixtures("require_database", "auto_embed")
def test_a_new_incident_is_embedded_and_edits_re_embed_it(api, db_session):
    created = api.post(
        "/api/incidents",
        json={"title": "Checkout timeouts", "priority": "P2", "affected_system": "Checkout"},
    ).json()
    incident_id = created["id"]

    [job] = embed_jobs(db_session, incident_id)
    assert job.status == JobStatus.SUCCEEDED
    assert job.steps[0].message.startswith(f"Embedded {created['external_ref']}'s profile")
    first = stored(db_session, incident_id)
    assert first.text.startswith("Checkout timeouts") and first.content_hash
    first_hash = first.content_hash

    # A change outside the profile (priority) queues nothing.
    api.patch(f"/api/incidents/{incident_id}", json={"priority": "P1"})
    assert len(embed_jobs(db_session, incident_id)) == 1

    # A change inside it (title) is embedded again.
    api.patch(f"/api/incidents/{incident_id}", json={"title": "Checkout requests time out"})
    assert len(embed_jobs(db_session, incident_id)) == 2
    again = stored(db_session, incident_id)
    assert again.text.startswith("Checkout requests time out")
    assert again.content_hash != first_hash


@pytest.mark.usefixtures("require_database", "auto_embed")
def test_confirming_a_cause_and_saving_a_resolution_re_embed(api, db_session):
    incident_id = api.post(
        "/api/incidents",
        json={"title": "Loyalty points missing", "priority": "P3", "affected_system": "Loyalty"},
    ).json()["id"]
    cause = RootCause(
        incident_id=incident_id,
        title="Queue consumer crashed",
        description="Out of memory.",
        source=RootCauseSource.AI,
        status=RootCauseStatus.SUSPECTED,
        created_by="incident-intelligence-ai",
    )
    db_session.add(cause)
    db_session.flush()

    response = api.patch(
        f"/api/root-causes/{cause.id}/status",
        json={"status": "confirmed", "note": "Heap dump shows it."},
    )
    assert response.status_code == 200, response.text
    assert "Confirmed root cause: Queue consumer crashed" in stored(db_session, incident_id).text

    response = api.put(
        f"/api/incidents/{incident_id}/resolution",
        json={"text": "Restarted the consumer with more memory.", "root_cause_id": cause.id},
    )
    assert response.status_code == 200, response.text
    text = stored(db_session, incident_id).text
    assert "Validated resolution: Restarted the consumer with more memory." in text
    assert len(embed_jobs(db_session, incident_id)) == 3  # created, confirmed, resolved


@pytest.mark.usefixtures("require_database", "auto_embed")
def test_an_unchanged_profile_is_not_sent_again(db_session):
    incident = Incident(title="Disk full", priority="P3", affected_system="rpt-db-02")
    db_session.add(incident)
    db_session.flush()
    service = IncidentIndexService(db_session)

    first = service.embed_incident(incident.id)
    before = len(calls(db_session, "embedding"))
    second = service.embed_incident(incident.id)

    assert first.embedded is True and second.embedded is False
    assert len(calls(db_session, "embedding")) == before  # no provider call


@pytest.mark.usefixtures("require_database", "auto_embed")
def test_waiting_jobs_are_not_duplicated(db_session, monkeypatch):
    monkeypatch.setattr(get_settings(), "job_execution", "worker")
    incident = Incident(title="Disk full", priority="P3", affected_system="rpt-db-02")
    db_session.add(incident)
    db_session.flush()
    service = IncidentIndexService(db_session)

    first = service.queue_embed(incident.id)
    second = service.queue_embed(incident.id)

    assert first is not None and second.id == first.id
    assert [job.status for job in embed_jobs(db_session, incident.id)] == [JobStatus.QUEUED]


@pytest.mark.usefixtures("require_database")
def test_nothing_is_queued_when_auto_embed_is_off(db_session):
    incident = Incident(title="Disk full", priority="P3", affected_system="rpt-db-02")
    db_session.add(incident)
    db_session.flush()

    assert IncidentIndexService(db_session).queue_embed(incident.id) is None
    assert embed_jobs(db_session, incident.id) == []


# --- Database: the evidence endpoint and the backfill command ---------------------------------


@pytest.mark.usefixtures("require_database")
def test_the_evidence_endpoint_resolves_ev_inc_ids(api, seeded):
    body = api.get("/api/evidence/EV-INC-10011").json()

    assert body == {
        "evidence_id": "EV-INC-10011",
        "kind": "incident",
        "incident_id": seeded["INC-10011"],
        "log_entry": None,
        "error_group": None,
        "marker": None,
        "tool_call": None,
    }
    assert api.get("/api/evidence/EV-INC-99999999").status_code == 404


@pytest.mark.usefixtures("require_database")
def test_the_backfill_command_is_idempotent(db_session, monkeypatch, capsys):
    from app.scripts import embed_incidents

    incident = Incident(title="Disk full", priority="P3", affected_system="rpt-db-02")
    db_session.add(incident)
    db_session.flush()
    monkeypatch.setattr(embed_incidents, "get_sessionmaker", lambda: lambda: db_session)
    monkeypatch.setattr(db_session, "close", lambda: None)

    assert embed_incidents.main([]) == 0
    assert embed_incidents.main([]) == 0

    first, second = capsys.readouterr().out.strip().splitlines()
    assert "embedded 1, unchanged 0" in first
    assert "embedded 0, unchanged 1" in second
