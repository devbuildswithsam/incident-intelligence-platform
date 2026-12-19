"""Advanced retrieval (IIAPP-4, ADR 0024): hybrid fusion, multi-query, re-ranking,
category filters, and the new ranking metrics.

Unit tests need nothing; the API tests use the real database and an in-process
Qdrant, with the sample documents (mock embedder) and fake re-rankers, so nothing
is downloaded.
"""

import pytest
from qdrant_client import QdrantClient

from app.ai.embeddings.sparse import encode_document, encode_query
from app.ai.errors import LLMUnavailable
from app.ai.evaluation.metrics import hit_at_k, ndcg_at_k, score_ranking
from app.ai.retrieval import FastEmbedReranker, build_reranker, sub_queries
from app.core.config import Settings, get_settings
from app.models.knowledge import EmbeddingConfig
from app.repositories.vector_repository import SearchQuery, VectorPoint, VectorRepository
from app.services.knowledge_search_service import KnowledgeSearchService
from tests.test_knowledge_search import TLS_QUESTION, api, docs, llm  # noqa: F401  (fixtures)

# --- Multi-query -------------------------------------------------------------------------------


def test_a_multi_line_search_text_is_split_into_focused_queries():
    text = (
        "Card payments failing\npayment-gateway\nCustomers see timeouts at checkout\n"
        "connection pool exhausted after <*> ms"
    )

    queries = sub_queries(text, max_queries=4)

    assert queries == [
        text,
        "Card payments failing",
        "Customers see timeouts at checkout",
        "connection pool exhausted after <*> ms",
    ]  # "payment-gateway" alone says too little
    assert sub_queries(text, max_queries=2) == queries[:2]
    assert sub_queries("How do I renew the TLS certificate?", 4) == [
        "How do I renew the TLS certificate?"
    ]


# --- Ranking metrics ---------------------------------------------------------------------------


def test_hit_rate_and_ndcg_count_each_expected_target_once():
    ranked = [{"other"}, {"a"}, {"a"}, {"b"}]

    assert hit_at_k(ranked, {"a", "b"}, 1) == 0.0
    assert hit_at_k(ranked, {"a", "b"}, 3) == 1.0
    # gains at ranks 2 and 4 (the second "a" adds nothing); ideal: ranks 1 and 2
    assert ndcg_at_k(ranked, {"a", "b"}, 5) == pytest.approx(
        (1 / 1.585 + 1 / 2.3219) / (1 + 1 / 1.585), abs=1e-3
    )
    assert ndcg_at_k([{"a"}, {"b"}], {"a", "b"}, 5) == 1.0
    assert hit_at_k(ranked, set(), 3) is None and ndcg_at_k(ranked, set(), 5) is None
    scores = score_ranking(ranked, [True] * 4, {"a"})
    assert (scores["hit@3"], scores["mrr"], scores["ndcg@5"]) == (1.0, 0.5, 0.6309)


# --- Hybrid fusion in Qdrant -------------------------------------------------------------------


def test_hybrid_search_also_finds_an_exact_word_the_dense_vectors_miss():
    """Point 1 is the dense neighbour; point 2 only shares the rare word
    `max_pool_size`. Dense search ranks 2 last; hybrid (RRF) brings it up, while
    the score reported stays the cosine similarity."""
    settings = Settings(_env_file=None, qdrant_url=":memory:")
    vectors = VectorRepository(QdrantClient(location=":memory:"), settings)
    config = EmbeddingConfig(id=1, fingerprint="f" * 16, dimension=3)
    vectors.ensure_collection(config)
    texts = {
        1: "database connections slow at checkout",
        2: "raise max_pool_size in the gateway config",
        3: "printer paper jam on the till",
        4: "loyalty points credited late",
    }
    dense = {1: [1.0, 0.1, 0.0], 2: [0.0, 0.2, 1.0], 3: [0.6, 0.8, 0.0], 4: [0.5, 0.5, 0.5]}
    vectors.upsert(
        config,
        [
            VectorPoint(i, dense[i], encode_document(texts[i]), {"source_type": "document"})
            for i in texts
        ],
    )
    question = "checkout slow: increase max_pool_size?"
    query = SearchQuery([1.0, 0.0, 0.0], encode_query(question))

    by_meaning = vectors.search(config, [query], 4, ["document"], hybrid=False)
    hybrid = vectors.search(config, [query], 2, ["document"], hybrid=True)

    assert [i for i, _ in by_meaning][0] == 1 and [i for i, _ in by_meaning][-1] == 2
    assert {i for i, _ in hybrid} == {1, 2}
    assert dict(hybrid)[2] == pytest.approx(0.0, abs=1e-6)  # still cosine: (1,0,0)·(0,.2,1)


# --- The search service ------------------------------------------------------------------------


class FakeReranker:
    name = "fake"

    def __init__(self, prefer: str = "", fail: bool = False) -> None:
        self.prefer, self.fail = prefer, fail
        self.calls: list[tuple[str, list[str]]] = []

    def scores(self, query, passages):
        self.calls.append((query, list(passages)))
        if self.fail:
            raise LLMUnavailable("model file missing")
        return [1.0 if self.prefer and self.prefer in p.lower() else 0.0 for p in passages]


def searcher(db_session, reranker=None) -> KnowledgeSearchService:
    return KnowledgeSearchService(db_session, make_llm=lambda: None, reranker=reranker)  # type: ignore[arg-type]


@pytest.mark.usefixtures("require_database")
def test_search_is_hybrid_by_default_and_multi_query_can_be_switched_on(
    api,  # noqa: F811
    docs,  # noqa: F811
    monkeypatch,
):
    plain = api.post("/api/knowledge/search", json={"query": TLS_QUESTION}).json()
    assert plain["retrieval"] == "hybrid" and plain["queries"] == [TLS_QUESTION]

    monkeypatch.setattr(get_settings(), "retrieval_multi_query", True)
    body = api.post(
        "/api/knowledge/search",
        json={"query": "Card payments failing\nconnection pool exhausted on the gateway"},
    ).json()

    assert body["retrieval"] == "hybrid, 3 queries"
    assert body["queries"][1:] == [
        "Card payments failing",
        "connection pool exhausted on the gateway",
    ]
    assert body["results"][0]["document_id"] == docs["payment"]
    assert all(0 <= hit["score"] <= 1 for hit in body["results"])  # cosine, as before
    assert all(hit["rerank_score"] is None for hit in body["results"])


@pytest.mark.usefixtures("require_database")
def test_the_reranker_reorders_the_candidates_and_sees_only_redacted_text(
    docs,  # noqa: F811
    db_session,
):
    reranker = FakeReranker(prefer="offline")
    question = f"{TLS_QUESTION} Mail me at ops.lead@example.com"

    outcome = searcher(db_session, reranker).search(question, top_k=3)

    assert outcome.retrieval == "hybrid, re-ranked"
    assert len(outcome.hits) == 3
    assert outcome.hits[0].document.id == docs["pos"]  # the fake prefers "offline"
    assert outcome.hits[0].rerank_score == 1.0
    [(query, passages)] = reranker.calls
    assert "ops.lead@example.com" not in query and "<EMAIL_1>" in query
    assert len(passages) > 3  # RETRIEVAL_CANDIDATES were re-ranked, then cut to top_k


@pytest.mark.usefixtures("require_database")
def test_a_failing_reranker_keeps_the_fused_order(docs, db_session):  # noqa: F811
    plain = searcher(db_session).search(TLS_QUESTION, top_k=3)
    failed = searcher(db_session, FakeReranker(fail=True)).search(TLS_QUESTION, top_k=3)

    assert failed.retrieval == "hybrid"
    assert [h.chunk.id for h in failed.hits] == [h.chunk.id for h in plain.hits]


@pytest.mark.usefixtures("require_database")
def test_search_and_ask_can_be_limited_to_document_categories(api, docs):  # noqa: F811
    body = api.post(
        "/api/knowledge/search", json={"query": TLS_QUESTION, "categories": ["guide"], "top_k": 10}
    ).json()

    assert body["results"] and {hit["document_id"] for hit in body["results"]} == {docs["pos"]}
    assert {hit["document_category"] for hit in body["results"]} == {"guide"}
    asked = api.post(
        "/api/knowledge/ask", json={"question": TLS_QUESTION, "categories": ["rca"]}
    ).json()
    assert all(s["document_id"] == docs["rca"] for s in asked.get("sources", []))
    bad = api.post("/api/knowledge/search", json={"query": "x", "categories": ["nope"]})
    assert bad.status_code == 422


@pytest.mark.usefixtures("require_database")
def test_dense_mode_without_multi_query_is_the_old_single_vector_search(
    docs,  # noqa: F811
    db_session,
    monkeypatch,
):
    service = searcher(db_session)
    monkeypatch.setattr(service.settings, "retrieval_mode", "dense")
    monkeypatch.setattr(service.settings, "retrieval_multi_query", False)

    outcome = service.search("Payments failing\nconnection pool exhausted", top_k=3)

    assert outcome.retrieval == "dense" and len(outcome.queries) == 1
    scores = [hit.score for hit in outcome.hits]
    assert scores == sorted(scores, reverse=True)  # plain nearest-neighbour order


# --- The FastEmbed re-ranker (a fake model: nothing downloaded) --------------------------------


class FakeCrossEncoder:
    def rerank(self, query, documents):
        return [float(len(d)) for d in documents]


def test_the_fastembed_reranker_scores_passages_and_reports_a_broken_model():
    reranker = FastEmbedReranker("tiny", loader=lambda _m, _c: FakeCrossEncoder())
    assert reranker.scores("q", ["a", "abc"]) == [1.0, 3.0]
    assert reranker.scores("q", []) == []

    def broken(_model, _cache):
        raise OSError("no network")

    with pytest.raises(LLMUnavailable, match="downloads the model"):
        FastEmbedReranker("tiny", loader=broken).scores("q", ["a"])


def test_the_reranker_setting(monkeypatch: pytest.MonkeyPatch):
    assert build_reranker(Settings(_env_file=None)) is None  # off by default
    monkeypatch.setenv("RERANKER", "fastembed")
    reranker = build_reranker(Settings(_env_file=None))
    assert isinstance(reranker, FastEmbedReranker)
    assert reranker.name == "fastembed/Xenova/ms-marco-MiniLM-L-6-v2"
