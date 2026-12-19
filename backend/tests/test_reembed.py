"""Tests for re-embedding after the embedding settings change (OPS-43, ADR 0011 section 7).

Two fake embedding models: the built-in mock at 384 dimensions (the default
settings) and the same mock at 128 dimensions (EMBEDDING_DIMENSION changed),
which gives a new fingerprint and vectors that can't be compared with the
old ones. The real database is used (every change is rolled back) with an
in-process Qdrant.
Jobs run inline (conftest), so POST /api/knowledge/reembed runs the whole job.
"""

import json
import logging
from contextlib import nullcontext
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.embeddings import MockEmbeddingProvider
from app.ai.errors import LLMRateLimited
from app.ai.llm import MockLlm
from app.api.documents import get_document_service
from app.api.knowledge import get_knowledge_service
from app.core.config import get_settings
from app.core.errors import RequestRejected
from app.models.audit_event import AuditEvent
from app.models.incident import Incident
from app.models.knowledge import (
    EmbeddingConfig,
    EmbeddingConfigStatus,
    KnowledgeChunk,
    KnowledgeSourceType,
)
from app.repositories.knowledge_repository import KnowledgeRepository
from app.scripts import reembed as reembed_script
from app.services.document_service import DocumentService
from app.services.incident_index_service import IncidentIndexService
from app.services.knowledge_index_service import KnowledgeIndexService
from app.services.knowledge_search_service import KnowledgeSearchService
from app.services.reembed_service import START_COMMAND, ReembedService, log_index_status
from app.services.sample_data_service import SampleDataService, load_sample_file
from app.services.similar_incident_service import SimilarIncidentService

pytestmark = pytest.mark.usefixtures("require_database")

SAMPLE_DATA = get_settings().sample_data_dir
DOCUMENTS = SAMPLE_DATA / "documents"
TLS_SOP = DOCUMENTS / "sop-tls-certificate-renewal.md"
PAYMENT_SOP = DOCUMENTS / "sop-payment-gateway-db-pool.md"
POS_GUIDE = DOCUMENTS / "guide-pos-offline-mode.txt"
TITLES = {
    item["file"]: item["title"]
    for item in json.loads((DOCUMENTS / "manifest.json").read_text("utf-8"))["documents"]
}
TLS_QUESTION = "How do I renew the TLS certificate of the API gateway?"
POS_QUESTION = "How do the POS terminals work in offline mode?"
NEW_DIMENSION = 128  # the second fake model


@pytest.fixture
def api(client: TestClient, db_session: Session, tmp_path: Path) -> TestClient:
    overrides = client.app.dependency_overrides  # type: ignore[attr-defined]
    overrides[get_document_service] = lambda: DocumentService(
        db_session, tmp_path / "uploads", 100_000
    )
    overrides[get_knowledge_service] = lambda: KnowledgeSearchService(db_session, make_llm=MockLlm)
    return client


def upload(api: TestClient, path: Path, category: str = "sop") -> int:
    response = api.post(
        "/api/documents",
        files={"file": (path.name, path.read_bytes(), "x/y")},
        data={"category": category, "title": TITLES[path.name]},
    )
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "ready"
    return response.json()["id"]


@pytest.fixture
def indexed(api: TestClient, db_session: Session) -> dict[str, int]:
    """Two sample documents and the 15 sample incidents, indexed with the first model."""
    ids = {"tls": upload(api, TLS_SOP), "payment": upload(api, PAYMENT_SOP)}
    SampleDataService(db_session).seed_incidents(
        load_sample_file(SAMPLE_DATA / "incidents" / "incidents.json")
    )
    IncidentIndexService(db_session).embed_all()
    ids["old_config"] = KnowledgeRepository(db_session).active_config().id  # type: ignore[union-attr]
    return ids


@pytest.fixture
def new_model(indexed: dict[str, int], monkeypatch: pytest.MonkeyPatch) -> None:
    """After indexing with the first model, switch the settings to the second one
    (as if .env changed)."""
    monkeypatch.setattr(get_settings(), "embedding_dimension", NEW_DIMENSION)


def search(api: TestClient, query: str = TLS_QUESTION) -> dict:
    response = api.post("/api/knowledge/search", json={"query": query})
    assert response.status_code == 200, response.text
    return response.json()


def assert_search_answers(api: TestClient, config_id: int, query: str = TLS_QUESTION) -> dict:
    """Search returns results, from this configuration: never an empty answer."""
    body = search(api, query)
    assert body["status"] == "ok", body
    assert body["results"], body
    assert body["embedding_config"]["id"] == config_id
    return body


def vector_of(db_session, row: KnowledgeChunk) -> list[float]:
    """The chunk's dense vector, read back from its configuration's Qdrant collection."""
    config = db_session.get(EmbeddingConfig, row.embedding_config_id)
    vector = KnowledgeRepository(db_session).stored_vector(config, row)
    assert vector is not None, f"chunk {row.id} has no vector"
    return vector


def chunks_of(db_session: Session, config_id: int, source_type: str, source_id: int) -> list:
    query = select(KnowledgeChunk).where(
        KnowledgeChunk.embedding_config_id == config_id,
        KnowledgeChunk.source_type == source_type,
        KnowledgeChunk.source_id == source_id,
    )
    return list(db_session.scalars(query.order_by(KnowledgeChunk.chunk_index)))


def ref(db_session: Session, external_ref: str) -> int:
    query = select(Incident.id).where(Incident.external_ref == external_ref)
    return db_session.scalars(query).one()


def config_events(db_session: Session) -> list[tuple[str, int]]:
    query = (
        select(AuditEvent)
        .where(AuditEvent.entity_type == "embedding_config")
        .order_by(AuditEvent.id)
    )
    return [(event.action, int(event.entity_id)) for event in db_session.scalars(query)]


# --- Detection -------------------------------------------------------------------------------


def test_the_status_reports_when_the_settings_differ_from_the_active_index(
    api, indexed, monkeypatch
):
    body = api.get("/api/knowledge/reembed").json()
    assert body["rebuild_needed"] is False and body["message"].startswith("Up to date")
    assert body["active"]["id"] == indexed["old_config"] and body["target"] is None
    assert body["active"]["chunks"] == body["active"]["embedded_chunks"] > 15

    monkeypatch.setattr(get_settings(), "embedding_dimension", NEW_DIMENSION)
    body = api.get("/api/knowledge/reembed").json()

    assert body["rebuild_needed"] is True
    assert body["settings_fingerprint"] == get_settings().embedding_fingerprint
    assert "isn't registered yet" in body["message"] and START_COMMAND in body["message"]
    assert body["active"]["id"] == indexed["old_config"] and body["job"] is None


def test_nothing_to_rebuild_when_the_settings_match(api, indexed):
    response = api.post("/api/knowledge/reembed")
    assert response.status_code == 409
    assert "Nothing to rebuild" in response.json()["detail"]


# --- The rebuild: no window where search returns nothing -------------------------------------


@pytest.mark.usefixtures("new_model")
def test_search_answers_through_every_step_and_the_switch_waits_for_the_end(
    api, indexed, db_session
):
    old = indexed["old_config"]
    service = ReembedService(db_session)
    target = KnowledgeIndexService(db_session).current_config()
    assert target.status == EmbeddingConfigStatus.BUILDING
    similar = SimilarIncidentService(db_session)
    payment_incident = ref(db_session, "INC-10025")

    def check(config_id: int) -> None:
        assert_search_answers(api, config_id)
        found = similar.similar(payment_incident)
        assert found.config.id == config_id and found.results

    check(old)
    service.prepare(target.id)
    check(old)
    documents = service.rebuild_documents(target)
    assert (documents.total, documents.embedded, documents.complete) == (2, 2, 0)
    check(old)  # the new vectors exist, but the switch hasn't happened
    incidents = service.rebuild_incidents(target)
    assert (incidents.total, incidents.embedded) == (15, 15)
    check(old)
    assert target.status == EmbeddingConfigStatus.BUILDING

    switched, replaced = service.switch(target.id)

    assert (switched.id, replaced.id) == (target.id, old)  # type: ignore[union-attr]
    assert switched.status == EmbeddingConfigStatus.ACTIVE
    assert db_session.get(EmbeddingConfig, old).status == EmbeddingConfigStatus.RETIRED
    check(target.id)
    body = assert_search_answers(api, target.id)
    assert body["embedding_config"]["dimension"] == NEW_DIMENSION
    # Each source was re-chunked from its redacted pages: same text, new vectors.
    new_rows = chunks_of(db_session, target.id, "document", indexed["tls"])
    old_rows = chunks_of(db_session, old, "document", indexed["tls"])
    assert [r.text for r in new_rows] == [r.text for r in old_rows]
    assert all(len(vector_of(db_session, r)) == NEW_DIMENSION for r in new_rows)


@pytest.mark.usefixtures("new_model")
def test_the_job_shows_progress_switches_and_is_audited(api, indexed, db_session):
    response = api.post("/api/knowledge/reembed")

    assert response.status_code == 202, response.text
    job = response.json()
    assert job["type"] == "reembed" and job["status"] == "succeeded", job
    messages = {step["name"]: step["message"] for step in job["steps"]}
    assert "2 documents and 15 incidents to index" in messages["prepare"]
    assert "2 of 2 documents" in messages["documents"] and "2 embedded now" in messages["documents"]
    assert "15 of 15 incidents" in messages["incidents"]
    assert "is active now" in messages["switch"] and "--cleanup" in messages["switch"]

    status = api.get("/api/knowledge/reembed").json()
    new = status["active"]["id"]
    assert status["rebuild_needed"] is False and new != indexed["old_config"]
    assert status["job"]["id"] == job["id"]
    assert_search_answers(api, new)
    assert config_events(db_session)[-4:] == [
        ("embedding_config.registered", new),
        ("embedding_config.rebuild_started", new),
        ("embedding_config.retired", indexed["old_config"]),
        ("embedding_config.activated", new),
    ]
    # Starting again: nothing left to do.
    assert api.post("/api/knowledge/reembed").status_code == 409


@pytest.mark.usefixtures("new_model")
def test_a_failed_job_keeps_the_old_index_and_a_retry_skips_finished_work(
    api, indexed, db_session, monkeypatch
):
    class FlakyNewModel(MockEmbeddingProvider):
        failing = True
        calls = 0

        def embed(self, texts):
            FlakyNewModel.calls += 1
            if FlakyNewModel.failing and FlakyNewModel.calls > 1:  # the second document
                raise LLMRateLimited("rate limit reached (HTTP 429).")
            return super().embed(texts)

    real = KnowledgeIndexService.provider_for

    def provider_for(self, config):
        if config.dimension == NEW_DIMENSION:
            return FlakyNewModel(NEW_DIMENSION)
        return real(self, config)

    monkeypatch.setattr(KnowledgeIndexService, "provider_for", provider_for)

    job = api.post("/api/knowledge/reembed").json()

    assert job["status"] == "failed"
    assert [s["status"] for s in job["steps"]] == ["succeeded", "failed", "pending", "pending"]
    assert "rate limit" in job["error"]
    assert_search_answers(api, indexed["old_config"])  # the old index still answers
    status = api.get("/api/knowledge/reembed").json()
    assert status["rebuild_needed"] is True and status["target"]["status"] == "building"

    FlakyNewModel.failing = False
    FlakyNewModel.calls = 0
    retried = api.post(f"/api/jobs/{job['id']}/retry").json()

    assert retried["status"] == "succeeded", retried
    documents = next(s for s in retried["steps"] if s["name"] == "documents")
    assert "1 embedded now, 1 already done" in documents["message"]
    assert_search_answers(api, status["target"]["id"])


# --- New content during a rebuild ------------------------------------------------------------


@pytest.mark.usefixtures("new_model")
def test_new_content_during_a_rebuild_is_embedded_into_both_indexes(api, indexed, db_session):
    old = indexed["old_config"]
    target = KnowledgeIndexService(db_session).current_config()

    pos = upload(api, POS_GUIDE, "guide")
    incident = ref(db_session, "INC-10011")
    db_session.execute(
        KnowledgeChunk.__table__.delete().where(  # type: ignore[attr-defined]
            KnowledgeChunk.source_type == "incident", KnowledgeChunk.source_id == incident
        )
    )
    outcome = IncidentIndexService(db_session).embed_incident(incident)

    for config_id, dimension in ((old, 384), (target.id, NEW_DIMENSION)):
        rows = chunks_of(db_session, config_id, "document", pos)
        assert rows and all(len(vector_of(db_session, row)) == dimension for row in rows)
        [profile] = chunks_of(db_session, config_id, "incident", incident)
        assert len(vector_of(db_session, profile)) == dimension
    assert outcome.config.id == target.id and outcome.embedded
    # The old index, still answering, already finds the new document.
    body = assert_search_answers(api, old, POS_QUESTION)
    assert body["results"][0]["document_id"] == pos


@pytest.mark.usefixtures("new_model")
def test_the_switch_first_catches_up_with_content_only_the_old_index_has(
    api, indexed, db_session, monkeypatch
):
    old = indexed["old_config"]
    service = ReembedService(db_session)
    target = KnowledgeIndexService(db_session).current_config()
    service.prepare(target.id)
    service.rebuild_documents(target)
    service.rebuild_incidents(target)

    # Another process still has the old settings and adds a document meanwhile.
    monkeypatch.setattr(get_settings(), "embedding_dimension", 384)
    pos = upload(api, POS_GUIDE, "guide")
    monkeypatch.setattr(get_settings(), "embedding_dimension", NEW_DIMENSION)
    assert chunks_of(db_session, old, "document", pos)
    assert not chunks_of(db_session, target.id, "document", pos)
    assert service.missing(target).documents == [pos]

    service.switch(target.id)

    assert not service.missing(target)
    assert all(
        len(vector_of(db_session, r)) == NEW_DIMENSION
        for r in chunks_of(db_session, target.id, "document", pos)
    )
    body = assert_search_answers(api, target.id, POS_QUESTION)
    assert body["results"][0]["document_id"] == pos


# --- Cleanup and switching back --------------------------------------------------------------


def test_cleanup_drops_the_retired_vectors_and_refuses_the_active_index(
    api, indexed, db_session, monkeypatch
):
    old = db_session.get(EmbeddingConfig, indexed["old_config"])
    service = ReembedService(db_session)
    with pytest.raises(RequestRejected, match="only retired"):
        service.cleanup(old.id)  # still active

    monkeypatch.setattr(get_settings(), "embedding_dimension", NEW_DIMENSION)
    job = api.post("/api/knowledge/reembed").json()
    assert job["status"] == "succeeded"
    new = KnowledgeRepository(db_session).active_config()
    with pytest.raises(RequestRejected, match="only retired"):
        service.cleanup(new.id)  # type: ignore[union-attr]

    [cleaned] = service.cleanup()

    assert cleaned.config.id == old.id and cleaned.deleted_chunks > 15
    knowledge = KnowledgeRepository(db_session)
    assert old.id not in knowledge.config_chunk_counts()
    assert not knowledge.collection_exists(old)
    assert knowledge.collection_exists(new)  # type: ignore[arg-type]
    assert_search_answers(api, new.id)  # type: ignore[union-attr]
    assert config_events(db_session)[-1] == ("embedding_config.cleaned_up", old.id)
    assert service.cleanup() == []  # nothing left


def test_switching_back_rebuilds_the_retired_configuration(api, indexed, db_session, monkeypatch):
    old = indexed["old_config"]
    monkeypatch.setattr(get_settings(), "embedding_dimension", NEW_DIMENSION)
    assert api.post("/api/knowledge/reembed").json()["status"] == "succeeded"
    ReembedService(db_session).cleanup()

    monkeypatch.setattr(get_settings(), "embedding_dimension", 384)  # back to the default
    status = api.get("/api/knowledge/reembed").json()
    assert status["rebuild_needed"] is True and status["target"]["status"] == "retired"
    job = api.post("/api/knowledge/reembed").json()

    assert job["status"] == "succeeded", job
    assert_search_answers(api, old)
    assert db_session.get(EmbeddingConfig, old).status == EmbeddingConfigStatus.ACTIVE
    assert ("embedding_config.revived", old) in config_events(db_session)
    assert KnowledgeRepository(db_session).collection_exists(db_session.get(EmbeddingConfig, old))


def test_an_abandoned_building_configuration_is_retired_by_the_next_rebuild(
    api, indexed, db_session, monkeypatch
):
    monkeypatch.setattr(get_settings(), "embedding_dimension", NEW_DIMENSION)
    abandoned = KnowledgeIndexService(db_session).current_config()
    monkeypatch.setattr(get_settings(), "chunk_size_chars", 800)  # changed again

    job = api.post("/api/knowledge/reembed").json()

    assert job["status"] == "succeeded"
    assert abandoned.status == EmbeddingConfigStatus.RETIRED
    active = KnowledgeRepository(db_session).active_config()
    assert active.chunking_version.endswith(":800:200")  # type: ignore[union-attr]
    assert ("embedding_config.abandoned", abandoned.id) in config_events(db_session)


# --- The command line ------------------------------------------------------------------------


def test_the_command_line_reports_rebuilds_and_cleans_up(
    api, indexed, db_session, monkeypatch, capsys
):
    monkeypatch.setattr(reembed_script, "get_sessionmaker", lambda: lambda: nullcontext(db_session))
    assert reembed_script.main([]) == 0
    assert "Up to date" in capsys.readouterr().out

    monkeypatch.setattr(get_settings(), "embedding_dimension", NEW_DIMENSION)
    assert reembed_script.main([]) == 0
    assert "The embedding settings changed" in capsys.readouterr().out

    assert reembed_script.main(["--start"]) == 0
    out = capsys.readouterr().out
    assert "Running re-embedding job" in out and "succeeded" in out and "Up to date" in out

    assert reembed_script.main(["--cleanup", "--config-id", str(indexed["old_config"])]) == 0
    assert "deleted" in capsys.readouterr().out
    active = KnowledgeRepository(db_session).active_config()
    assert reembed_script.main(["--cleanup", "--config-id", str(active.id)]) == 1  # type: ignore[union-attr]
    assert "Refused" in capsys.readouterr().out


def test_the_start_command_can_only_queue_the_job(api, indexed, db_session, monkeypatch, capsys):
    monkeypatch.setattr(reembed_script, "get_sessionmaker", lambda: lambda: nullcontext(db_session))
    monkeypatch.setattr(get_settings(), "job_execution", "worker")
    monkeypatch.setattr(get_settings(), "embedding_dimension", NEW_DIMENSION)

    assert reembed_script.main(["--start", "--queue"]) == 0
    assert "is queued" in capsys.readouterr().out
    job, created = ReembedService(db_session).start()  # one at a time
    assert not created and job.status == "queued"
    assert KnowledgeRepository(db_session).active_config().id == indexed["old_config"]  # type: ignore[union-attr]


def test_the_source_types_are_complete_after_a_rebuild(api, indexed, db_session, new_model):
    assert api.post("/api/knowledge/reembed").json()["status"] == "succeeded"
    knowledge = KnowledgeRepository(db_session)
    active = knowledge.active_config()
    documents = knowledge.indexed_sources(active.id, KnowledgeSourceType.DOCUMENT)  # type: ignore[union-attr]
    incidents = knowledge.indexed_sources(active.id, KnowledgeSourceType.INCIDENT)  # type: ignore[union-attr]
    assert set(documents) == {indexed["tls"], indexed["payment"]} and all(documents.values())
    assert len(incidents) == 15 and all(incidents.values())


def test_startup_logs_a_warning_when_a_rebuild_is_needed(indexed, db_session, monkeypatch, caplog):
    # Alembic's logging setup (run by the test database fixture) disables existing loggers.
    monkeypatch.setattr(logging.getLogger("app.services.reembed_service"), "disabled", False)
    caplog.set_level(logging.INFO, logger="app.services.reembed_service")
    assert log_index_status(db_session).rebuild_needed is False  # type: ignore[union-attr]
    assert "Up to date" in caplog.text

    monkeypatch.setattr(get_settings(), "embedding_dimension", NEW_DIMENSION)
    caplog.clear()
    assert log_index_status(db_session).rebuild_needed is True  # type: ignore[union-attr]
    [record] = caplog.records
    assert record.levelname == "WARNING" and START_COMMAND in record.getMessage()


def test_an_older_configuration_is_chunked_with_its_own_sizes(db_session):
    service = KnowledgeIndexService(db_session)
    config = EmbeddingConfig(chunking_version="md-headings-v1:800:100")
    assert service.chunk_sizes(config) == (800, 100)
    settings = get_settings()
    odd = EmbeddingConfig(chunking_version="something-else")
    assert service.chunk_sizes(odd) == (settings.chunk_size_chars, settings.chunk_overlap_chars)
