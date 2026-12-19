"""Vectors in Qdrant, kept in step with Postgres (IIAPP-3, ADR 0020).

Sparse (BM25) vectors, payload metadata, deleting a document (admins only),
the re-index script and a Qdrant that can't be reached. The real database is
used (every change is rolled back) with an in-process Qdrant.
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from qdrant_client.http.exceptions import ResponseHandlingException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.embeddings.sparse import encode_document, encode_query, word_id, words
from app.core.config import get_settings
from app.models.audit_event import AuditEvent
from app.models.document import Document, DocumentPage
from app.models.job import Job, JobStatus
from app.models.knowledge import KnowledgeChunk
from app.models.user import Role
from app.repositories.knowledge_repository import KnowledgeRepository
from app.repositories.vector_repository import (
    SearchQuery,
    VectorPoint,
    VectorRepository,
    VectorStoreUnavailable,
    scratch_collections,
)
from app.scripts import reindex
from app.services.incident_index_service import IncidentIndexService
from app.services.knowledge_index_service import KnowledgeIndexService
from app.services.reindex_service import ReindexService
from tests.test_auth import WRITE, auth_on  # noqa: F401  (fixture)
from tests.test_knowledge_index import GUIDE, SOP, api, upload  # noqa: F401  (fixture)
from tests.test_roles import as_role, people  # noqa: F401  (fixture)
from tests.test_similar_incidents import seeded  # noqa: F401  (fixture)


def points_of(db_session: Session, source_type: str, source_id: int) -> list:
    """The Qdrant points of one document or incident in the current configuration."""
    config = KnowledgeIndexService(db_session).current_config()
    vectors = VectorRepository()
    points, _ = vectors.client.scroll(vectors.collection_name(config), limit=1000)
    return [
        p
        for p in points
        if p.payload == p.payload | {"source_type": source_type, "source_id": source_id}
    ]


def chunk_rows(db_session: Session, source_type: str, source_id: int) -> list[KnowledgeChunk]:
    query = select(KnowledgeChunk).where(
        KnowledgeChunk.source_type == source_type, KnowledgeChunk.source_id == source_id
    )
    return list(db_session.scalars(query))


# --- Sparse vectors ----------------------------------------------------------------------------


def test_words_keep_identifiers_whole_and_drop_stop_words():
    assert words("The max_pool_size of payment-gateway is NOT v2.4 (EV-LOG-1)") == [
        "max_pool_size",
        "payment-gateway",
        "not",
        "v2.4",
        "ev-log-1",
    ]


def test_a_word_used_more_often_weighs_more_but_with_diminishing_returns():
    once = encode_document("timeout")
    twice = encode_document("timeout timeout")
    ten = encode_document(" ".join(["timeout"] * 10))

    assert once.indices == twice.indices == [word_id("timeout")]
    assert once.values[0] < twice.values[0] < ten.values[0] < 2.2  # BM25 caps at k1 + 1
    three = encode_document("timeout timeout timeout")
    assert twice.values[0] - once.values[0] > three.values[0] - twice.values[0]


def test_sparse_vectors_are_stable_and_sorted():
    text = "connection pool exhausted on payment-gateway, pool size 20"
    first, second = encode_document(text), encode_document(text)

    assert first == second and first.indices == sorted(first.indices)
    assert word_id("pool") == 4026983275  # the same in every process and release
    query = encode_query("pool pool exhausted")
    assert query.values == [1.0, 1.0] and set(query.indices) <= set(first.indices)
    assert encode_document("the of and") == encode_query("")  # nothing left: empty


# --- Payload and metadata ----------------------------------------------------------------------


def test_an_incident_profile_point_carries_redacted_metadata(seeded, db_session):  # noqa: F811
    incident_id = seeded["INC-10011"]
    [point] = points_of(db_session, "incident", incident_id)

    payload = point.payload
    assert payload["incident_id"] == incident_id and payload["chunk_index"] == 0
    assert {"service", "category", "environment", "started_at"} <= set(payload)
    [row] = chunk_rows(db_session, "incident", incident_id)
    assert point.id == row.id and row.embedded_at is not None
    assert "@" not in str(payload)  # no e-mail addresses or other personal data


def test_a_stored_vector_is_read_back_only_for_an_embedded_chunk(seeded, db_session):  # noqa: F811
    service = IncidentIndexService(db_session)
    config = service.index.current_config()
    stored = service.stored_chunk(config, seeded["INC-10025"])

    vector = KnowledgeRepository(db_session).stored_vector(config, stored)

    assert vector is not None and len(vector) == config.dimension
    stored.embedded_at = None  # not marked embedded: not trusted
    assert KnowledgeRepository(db_session).stored_vector(config, stored) is None


# --- Deleting a document -----------------------------------------------------------------------


def test_deleting_a_document_removes_its_chunks_vectors_pages_and_file(
    api,  # noqa: F811
    db_session,
    tmp_path: Path,
):
    sop, guide = upload(api, SOP, "sop"), upload(api, GUIDE, "guide")
    assert points_of(db_session, "document", sop["id"])
    stored = tmp_path / "uploads" / db_session.get(Document, sop["id"]).storage_path
    assert stored.is_file()

    response = api.delete(f"/api/documents/{sop['id']}")

    assert response.status_code == 204, response.text
    assert points_of(db_session, "document", sop["id"]) == []
    assert chunk_rows(db_session, "document", sop["id"]) == []
    assert db_session.get(Document, sop["id"]) is None
    pages = select(DocumentPage).where(DocumentPage.document_id == sop["id"])
    assert db_session.scalars(pages).all() == []
    assert not stored.exists()
    # The other document is untouched, and search no longer finds the deleted one.
    assert points_of(db_session, "document", guide["id"])
    hits = api.post(
        "/api/knowledge/search", json={"query": "database connection pool", "top_k": 20}
    ).json()["results"]
    assert hits and {hit["document_id"] for hit in hits} == {guide["id"]}
    event = db_session.scalars(
        select(AuditEvent).where(AuditEvent.action == "document.deleted")
    ).one()
    assert event.entity_id == str(sop["id"]) and event.before["chunks"] > 0
    assert api.delete(f"/api/documents/{sop['id']}").status_code == 404


def test_a_document_still_being_ingested_cannot_be_deleted(api, db_session):  # noqa: F811
    sop = upload(api, SOP, "sop")
    document = db_session.get(Document, sop["id"])
    db_session.get(Job, document.job_id).status = JobStatus.RUNNING  # a worker has it
    db_session.flush()

    response = api.delete(f"/api/documents/{sop['id']}")

    assert response.status_code == 409 and "still being ingested" in response.json()["detail"]
    assert points_of(db_session, "document", sop["id"])


@pytest.mark.usefixtures("require_database", "auth_on", "people")
@pytest.mark.parametrize("role", [Role.VIEWER, Role.ENGINEER, Role.LEAD])
def test_only_an_admin_may_delete_a_document(api, db_session, role):  # noqa: F811
    sop = upload_as_admin(api)
    as_role(api, role)

    response = api.delete(f"/api/documents/{sop['id']}", headers=WRITE)

    assert response.status_code == 403 and "knowledge:manage" in response.json()["detail"]
    assert db_session.get(Document, sop["id"]) is not None
    assert points_of(db_session, "document", sop["id"])


def upload_as_admin(client: TestClient) -> dict:
    as_role(client, Role.ADMIN)
    response = client.post(
        "/api/documents",
        files={"file": (SOP.name, SOP.read_bytes(), "x/y")},
        data={"category": "sop"},
        headers=WRITE,
    )
    assert response.status_code == 201, response.text
    return response.json()


# --- Re-index ----------------------------------------------------------------------------------


def test_reindex_repairs_a_wiped_qdrant_and_removes_stray_points(
    api,  # noqa: F811
    seeded,  # noqa: F811
    db_session,
):
    sop = upload(api, SOP, "sop")
    config = KnowledgeIndexService(db_session).current_config()
    repository = KnowledgeRepository(db_session)
    before = repository.vectors.point_ids(config)
    assert before == repository.embedded_chunk_ids(config.id)

    repository.drop_collection(config)  # the Qdrant volume was lost
    repository.create_collection(config)
    stray = VectorPoint(
        987_654_321,
        [1.0] + [0.0] * (config.dimension - 1),
        encode_document("stray"),
        {"source_type": "document", "source_id": -1},
    )
    repository.vectors.upsert(config, [stray])

    [result] = ReindexService(db_session).run()

    assert result.orphan_points == 1 and result.missing_points == len(before)
    assert result.documents.embedded == 1 and result.incidents.embedded == 15
    after = repository.vectors.point_ids(config)
    assert after == repository.embedded_chunk_ids(config.id) and 987_654_321 not in after
    assert points_of(db_session, "document", sop["id"])
    again = ReindexService(db_session).run()[0]  # nothing left to do
    assert (again.orphan_points, again.missing_points, again.documents.embedded) == (0, 0, 0)
    assert again.incidents.embedded == 0


def test_reindex_fresh_rebuilds_every_point(api, db_session):  # noqa: F811
    upload(api, SOP, "sop")
    config = KnowledgeIndexService(db_session).current_config()
    old_ids = KnowledgeRepository(db_session).vectors.point_ids(config)

    [result] = ReindexService(db_session).run(fresh=True)

    assert result.missing_points == len(old_ids) and result.documents.embedded == 1
    assert KnowledgeRepository(db_session).vectors.point_ids(config) == old_ids
    actions = db_session.scalars(
        select(AuditEvent.action).where(AuditEvent.action == "embedding_config.reindexed")
    ).all()
    assert actions == ["embedding_config.reindexed"]


# --- Qdrant down -------------------------------------------------------------------------------


def test_an_unreachable_qdrant_answers_503_not_500(api, db_session, monkeypatch):  # noqa: F811
    upload(api, SOP, "sop")

    def down(*_args, **_kwargs):
        raise ResponseHandlingException(ConnectionRefusedError("connection refused"))

    monkeypatch.setattr(VectorRepository().client, "query_points", down)

    response = api.post("/api/knowledge/search", json={"query": "connection pool"})

    assert response.status_code == 503
    assert "Qdrant" in response.json()["detail"]


def test_the_reindex_script_explains_an_unreachable_qdrant(monkeypatch, capsys):
    def down(*_args, **_kwargs):
        raise VectorStoreUnavailable("Qdrant: ResponseHandlingException: connection refused")

    monkeypatch.setattr(ReindexService, "run", down)

    assert reindex.main([]) == 1
    assert "Is Qdrant running (QDRANT_URL)?" in capsys.readouterr().out


def test_the_evaluation_writes_to_scratch_collections_that_are_dropped(db_session):
    real = KnowledgeIndexService(db_session).current_config()
    client = VectorRepository().client

    with scratch_collections("eval"):
        get_settings.cache_clear()  # the evaluation rebuilds its settings: the prefix stays
        scratch = VectorRepository().ensure_collection(real)
        assert scratch.startswith("incident_intelligence_eval_cfg")
        assert client.collection_exists(scratch)

    assert get_settings().qdrant_collection_prefix == "incident_intelligence"
    assert not client.collection_exists(scratch)
    assert client.collection_exists(VectorRepository().collection_name(real))  # untouched


def test_writing_vectors_recreates_a_missing_collection(api, db_session):  # noqa: F811
    config = KnowledgeIndexService(db_session).current_config()
    vectors = VectorRepository()
    # Wiped behind the app's back (a lost volume): the app still thinks it exists.
    vectors.client.delete_collection(vectors.collection_name(config))
    query = SearchQuery.dense_only([1.0] * config.dimension)
    assert vectors.search(config, [query], 5, ["document"]) == []

    sop = upload(api, SOP, "sop")

    assert sop["embedded_chunk_count"] == sop["chunk_count"] > 0
    assert points_of(db_session, "document", sop["id"])
