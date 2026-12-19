"""Tests for chunking + embedding during ingestion, vectors stored in Qdrant (OPS-39, IIAPP-3).

The real database is used (every change is rolled back) with an in-process Qdrant.
Ingestion runs inline (conftest) with the default mock embedder, so no
network or model is needed.
"""

import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.ai.embeddings import MockEmbeddingProvider
from app.ai.embeddings.sparse import encode_document
from app.ai.errors import LLMRateLimited
from app.api.documents import get_document_service
from app.core.config import CHUNKING_STRATEGY_VERSION, get_settings
from app.models.knowledge import EmbeddingConfig, EmbeddingConfigStatus, KnowledgeChunk
from app.models.llm_call import LlmCall
from app.repositories.knowledge_repository import KnowledgeRepository
from app.repositories.vector_repository import DENSE, SPARSE, SearchQuery, VectorRepository
from app.services.audit_service import AuditService
from app.services.document_service import DocumentService
from app.services.knowledge_index_service import KnowledgeIndexService

pytestmark = pytest.mark.usefixtures("require_database")

DOCUMENTS = get_settings().sample_data_dir / "documents"
SOP = DOCUMENTS / "sop-payment-gateway-db-pool.md"
GUIDE = DOCUMENTS / "guide-pos-offline-mode.txt"
RCA_PDF = DOCUMENTS / "rca-INC-10006-loyalty-consumer-oom.pdf"


@pytest.fixture
def api(client: TestClient, db_session: Session, tmp_path: Path) -> TestClient:
    client.app.dependency_overrides[get_document_service] = lambda: DocumentService(  # type: ignore[attr-defined]
        db_session, tmp_path / "uploads", 100_000
    )
    return client


def upload(api: TestClient, path: Path, category: str = "other") -> dict:
    response = api.post(
        "/api/documents",
        files={"file": (path.name, path.read_bytes(), "x/y")},
        data={"category": category},
    )
    assert response.status_code == 201, response.text
    return response.json()


def embedding_calls(db_session: Session, job_id: int) -> list[LlmCall]:
    query = select(LlmCall).where(LlmCall.job_id == job_id).order_by(LlmCall.id)
    return list(db_session.scalars(query))


# --- The schema ----------------------------------------------------------------------------


def test_the_vector_extension_is_enabled(db_session):
    version = db_session.execute(
        text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
    ).scalar()
    assert version is not None


# --- Embedding configurations ---------------------------------------------------------------


def test_the_first_configuration_is_registered_active_with_its_own_collection(db_session):
    service = KnowledgeIndexService(db_session)
    config = service.current_config()

    settings = get_settings()
    assert config.fingerprint == settings.embedding_fingerprint
    assert (config.provider, config.model, config.model_version) == ("mock", "mock-hash", "1")
    assert config.dimension == settings.embedding_dimension
    assert config.chunking_version == f"{CHUNKING_STRATEGY_VERSION}:1200:200"
    assert config.status == EmbeddingConfigStatus.ACTIVE and config.activated_at is not None
    assert service.current_config().id == config.id  # registered once

    vectors = VectorRepository()
    name = vectors.collection_name(config)
    assert name == f"incident_intelligence_cfg{config.id}_{config.fingerprint}"
    info = vectors.client.get_collection(name)
    dense = info.config.params.vectors[DENSE]  # type: ignore[index]
    assert dense.size == config.dimension and dense.distance.value == "Cosine"
    assert info.config.params.sparse_vectors[SPARSE].modifier.value == "idf"  # type: ignore[index]
    events = AuditService(db_session).history("embedding_config", config.id)
    assert [event.action for event in events] == ["embedding_config.registered"]


def test_changed_settings_register_a_building_configuration(db_session, monkeypatch):
    first = KnowledgeIndexService(db_session).current_config()
    monkeypatch.setattr(get_settings(), "chunk_size_chars", 800)

    second = KnowledgeIndexService(db_session).current_config()

    assert second.id != first.id and second.fingerprint != first.fingerprint
    assert second.chunking_version.endswith(":800:200")
    assert second.status == EmbeddingConfigStatus.BUILDING  # until re-embedding (OPS-43)
    assert first.status == EmbeddingConfigStatus.ACTIVE  # searches keep using it
    assert KnowledgeRepository(db_session).collection_exists(second)


# --- Ingestion: chunk and embed ---------------------------------------------------------------


def test_a_markdown_sop_is_chunked_and_embedded_with_full_metadata(api, db_session):
    body = upload(api, SOP, "sop")

    steps = {step["name"]: step for step in body["job"]["steps"]}
    assert [s["status"] for s in steps.values()] == ["succeeded"] * 5
    assert steps["chunk"]["message"].startswith("Cut 1 page into ")
    assert "with mock/mock-hash (384 dimensions) in 1 call" in steps["embed"]["message"]
    assert body["chunk_count"] > 3
    assert body["embedded_chunk_count"] == body["chunk_count"]

    result = api.get(f"/api/documents/{body['id']}/chunks").json()
    config = result["embedding_config"]
    assert config == {
        **config,
        "provider": "mock",
        "model": "mock-hash",
        "model_version": "1",
        "dimension": 384,
        "chunking_version": "md-headings-v1:1200:200",
        "status": "active",
    }
    chunks = result["chunks"]
    assert len(chunks) == body["chunk_count"]
    assert [c["chunk_index"] for c in chunks] == list(range(len(chunks)))
    assert all(c["embedded"] and c["embedded_at"] and c["created_at"] for c in chunks)
    assert all(c["page"] is None for c in chunks)  # Markdown: cited by heading, not page
    assert chunks[1]["section"].endswith("> When to use this SOP")
    # Each chunk is an exact slice of the stored, redacted page.
    [page] = api.get(f"/api/documents/{body['id']}/pages").json()
    for chunk in chunks:
        assert page["text"][chunk["char_start"] : chunk["char_end"]] == chunk["text"]
    # Only redacted text was chunked (and so embedded).
    everything = "\n".join(c["text"] for c in chunks)
    assert "payments-oncall@abc-tech.example" not in everything
    assert "<EMAIL_1>" in everything

    # The vectors themselves, in Qdrant: one point per chunk, with the chunk's ID.
    rows = db_session.scalars(
        select(KnowledgeChunk)
        .where(KnowledgeChunk.source_id == body["id"])
        .order_by(KnowledgeChunk.chunk_index)
    ).all()
    config = KnowledgeIndexService(db_session).current_config()
    vectors = VectorRepository()
    points = {
        point.id: point
        for point in vectors.client.retrieve(
            vectors.collection_name(config), [row.id for row in rows], with_vectors=True
        )
    }
    mock = MockEmbeddingProvider(dimension=384)
    for row in rows:
        assert row.embedded_at is not None
        point = points[row.id]
        dense = point.vector[DENSE]  # type: ignore[index]
        assert len(dense) == 384
        assert math.sqrt(sum(x * x for x in dense)) == pytest.approx(1.0, abs=1e-5)
        embedded = f"{row.section}\n\n{row.text}" if row.section else row.text
        assert dense == pytest.approx(mock.vector(embedded), abs=1e-5)
        sparse = point.vector[SPARSE]  # type: ignore[index]
        assert sparse.indices == encode_document(embedded).indices
        assert point.payload == {
            "source_type": "document",
            "source_id": body["id"],
            "chunk_index": row.chunk_index,
            "document_id": body["id"],
            "category": body["category"],
            "file_type": "markdown",
            "uploaded_at": point.payload["uploaded_at"],  # type: ignore[index]
        }


def test_each_embedding_batch_is_recorded_in_llm_calls(api, db_session, monkeypatch):
    monkeypatch.setattr(get_settings(), "embedding_batch_size", 3)
    body = upload(api, SOP, "sop")

    calls = embedding_calls(db_session, body["job_id"])
    assert len(calls) == math.ceil(body["chunk_count"] / 3)
    assert {(c.provider, c.model, c.purpose, c.status) for c in calls} == {
        ("mock", "mock-hash", "embedding", "ok")
    }
    assert all(c.latency_ms >= 0 and c.attempts == 1 for c in calls)


def test_a_pdf_keeps_page_numbers_on_its_chunks(api):
    body = upload(api, RCA_PDF, "rca")
    chunks = api.get(f"/api/documents/{body['id']}/chunks").json()["chunks"]

    assert {c["page"] for c in chunks} == {1, 2, 3}
    assert all(c["section"] is None for c in chunks)
    everything = "\n".join(c["text"] for c in chunks)
    assert "priya.menon@abc-tech.example" not in everything


def test_cosine_search_in_qdrant_finds_the_right_chunk(api, db_session):
    upload(api, SOP, "sop")
    upload(api, GUIDE, "guide")
    config = KnowledgeIndexService(db_session).current_config()
    query = MockEmbeddingProvider(dimension=config.dimension).vector(
        "POS terminals offline mode queued sales"
    )

    [(chunk, score)] = KnowledgeRepository(db_session).search(
        config, [SearchQuery.dense_only(query)], 1
    )

    guide_id = db_session.scalars(
        select(KnowledgeChunk.source_id).where(KnowledgeChunk.text.contains("offline"))
    ).first()
    assert chunk.source_id == guide_id
    assert 0 < score <= 1


def test_a_provider_error_fails_the_document_and_a_retry_resumes(api, db_session, monkeypatch):
    class FlakyProvider(MockEmbeddingProvider):
        failing = True

        def embed(self, texts):
            if FlakyProvider.failing:
                error = LLMRateLimited("localhost rate limit reached (HTTP 429).")
                error.attempts = 3
                raise error
            return super().embed(texts)

    monkeypatch.setattr(
        KnowledgeIndexService, "provider_for", lambda self, config: FlakyProvider(384)
    )
    body = upload(api, GUIDE, "guide")

    assert body["status"] == "failed"
    assert body["error"].startswith("Embedding failed: localhost rate limit")
    assert body["job"]["status"] == "failed"
    assert [s["status"] for s in body["job"]["steps"]] == [
        "succeeded",
        "succeeded",
        "succeeded",
        "failed",
        "pending",
    ]
    assert body["chunk_count"] > 0 and body["embedded_chunk_count"] == 0
    [failed_call] = embedding_calls(db_session, body["job_id"])
    assert (failed_call.status, failed_call.error_kind, failed_call.attempts) == (
        "error",
        "rate_limited",
        3,
    )

    FlakyProvider.failing = False
    retried = api.post(f"/api/jobs/{body['job_id']}/retry").json()
    assert retried["status"] == "succeeded"
    detail = api.get(f"/api/documents/{body['id']}").json()
    assert detail["status"] == "ready" and detail["error"] is None
    assert detail["embedded_chunk_count"] == detail["chunk_count"] == body["chunk_count"]


def test_chunks_of_another_configuration_are_not_shown(api, db_session, monkeypatch):
    body = upload(api, GUIDE, "guide")
    monkeypatch.setattr(get_settings(), "embedding_dimension", 128)  # new fingerprint

    result = api.get(f"/api/documents/{body['id']}/chunks").json()
    assert result == {"document_id": body["id"], "embedding_config": None, "chunks": []}
    assert api.get(f"/api/documents/{body['id']}").json()["chunk_count"] == 0
    assert db_session.scalars(select(EmbeddingConfig)).all()  # the old one is still there


def test_the_list_shows_chunk_counts_and_the_embedding_model(api, monkeypatch):
    """OPS-44: the Knowledge page shows each document's embedding model."""
    body = upload(api, SOP, "sop")
    item = next(d for d in api.get("/api/documents").json() if d["id"] == body["id"])
    assert item["chunk_count"] == item["embedded_chunk_count"] == body["chunk_count"] > 0
    assert item["embedding_model"] == {
        "provider": "mock",
        "model": "mock-hash",
        "model_version": "1",
        "dimension": 384,
    }
    assert "job" not in item  # the list stays light

    monkeypatch.setattr(get_settings(), "embedding_dimension", 128)  # not embedded with it yet
    item = next(d for d in api.get("/api/documents").json() if d["id"] == body["id"])
    assert (item["chunk_count"], item["embedded_chunk_count"], item["embedding_model"]) == (
        0,
        0,
        None,
    )


def test_chunks_of_an_unknown_document(api):
    assert api.get("/api/documents/999999/chunks").status_code == 404
