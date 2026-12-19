"""Knowledge base search and questions (OPS-40) and re-embedding (OPS-43).

All logic is in KnowledgeSearchService and ReembedService."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.ai.llm import build_llm
from app.api.security import role
from app.core.config import get_settings
from app.db.session import get_db
from app.models.user import Role
from app.schemas.job import JobRead
from app.schemas.knowledge import (
    AskRequest,
    AskResponse,
    IndexStatusResponse,
    SearchRequest,
    SearchResponse,
)
from app.services.knowledge_search_service import KnowledgeSearchService
from app.services.reembed_service import ReembedService

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


def get_knowledge_service(db: Annotated[Session, Depends(get_db)]) -> KnowledgeSearchService:
    return KnowledgeSearchService(db, make_llm=lambda: build_llm(get_settings()))


Service = Annotated[KnowledgeSearchService, Depends(get_knowledge_service)]
ERRORS: dict[int | str, dict[str, str]] = {
    503: {"description": "The embedding provider or the language model can't be reached"},
}


@router.post("/search", responses=ERRORS)
@role(Role.VIEWER)  # a POST only because the query is a body; it reads
def search(body: SearchRequest, service: Service) -> SearchResponse:
    """The `top_k` best chunks for the query, from the **active** embedding configuration
    only: found by meaning and by exact words (hybrid, IIAPP-4), optionally re-ranked,
    and only from `categories` if given. Each result has its cosine `score` and whether
    it is `relevant` enough to answer from (RAG_MIN_SCORE, RAG_MIN_KEYWORD_COVERAGE).
    The query is redacted before it is embedded or re-ranked."""
    categories = [category.value for category in body.categories]
    return SearchResponse.from_outcome(service.search(body.query, body.top_k, categories))


@router.post("/ask", responses={**ERRORS, 502: {"description": "The model's answer was invalid"}})
@role(Role.VIEWER)  # asking reads the knowledge base
def ask(body: AskRequest, service: Service) -> AskResponse:
    """Answer a question from the knowledge base only, citing `EV-DOC-<doc>#c<n>` passages.

    `status`: `answered` (cited), `unsupported` (the model cited none of its passages:
    a warning), `insufficient_evidence` (nothing relevant found: no guessing) or
    `reindexing`. Only the redacted question and passages are sent to the model."""
    categories = [category.value for category in body.categories]
    return AskResponse.from_outcome(service.ask(body.question, body.top_k, categories))


def get_reembed_service(db: Annotated[Session, Depends(get_db)]) -> ReembedService:
    return ReembedService(db)


Reembed = Annotated[ReembedService, Depends(get_reembed_service)]


@router.get("/reembed")
def reembed_status(service: Reembed) -> IndexStatusResponse:
    """Does the index use the configured embedding settings? `rebuild_needed` is true when
    the settings point to another configuration than the **active** one (searches keep
    using the active one). Lists every configuration with its chunk counts, and the
    latest re-embedding job with its steps' progress."""
    return IndexStatusResponse.from_status(service.status())


@router.post(
    "/reembed",
    status_code=202,
    responses={409: {"description": "The active index already uses the settings"}},
)
@role(Role.ADMIN)  # rebuilds the whole index: costly, affects everyone
def start_reembed(service: Reembed) -> JobRead:
    """Queue a re-embedding job for the configured settings (or return the one already
    queued or running). Follow it with GET /api/jobs/{id}. The old index answers
    searches until the job switches to the new one. Drop the old vectors afterwards with
    `python -m app.scripts.reembed --cleanup`."""
    job, _created = service.start()
    return JobRead.model_validate(job)
