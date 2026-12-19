"""Database queries for knowledge base documents. No business rules, no commits."""

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models.document import Document, DocumentCategory, DocumentPage, DocumentStatus


class DocumentRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, document_id: int) -> Document | None:
        return self.session.get(Document, document_id)

    def get_many(self, document_ids: list[int]) -> dict[int, Document]:
        """The documents with these IDs, by ID (missing ones are left out)."""
        if not document_ids:
            return {}
        query = select(Document).where(Document.id.in_(document_ids))
        return {document.id: document for document in self.session.scalars(query)}

    def add(self, document: Document) -> Document:
        self.session.add(document)
        return document

    def find_by_hash(self, sha256: str) -> Document | None:
        return self.session.scalars(select(Document).where(Document.sha256 == sha256)).first()

    def list_documents(
        self,
        category: DocumentCategory | None = None,
        status: DocumentStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Document]:
        """Newest upload first."""
        query = select(Document).order_by(Document.uploaded_at.desc(), Document.id.desc())
        if category is not None:
            query = query.where(Document.category == category)
        if status is not None:
            query = query.where(Document.status == status)
        return list(self.session.scalars(query.limit(limit).offset(offset)))

    def ready_ids(self) -> list[int]:
        """IDs of the documents whose redacted text is stored ("ready"), oldest first."""
        query = select(Document.id).where(Document.status == DocumentStatus.READY)
        return list(self.session.scalars(query.order_by(Document.id)))

    def pages(self, document_id: int) -> list[DocumentPage]:
        query = (
            select(DocumentPage)
            .where(DocumentPage.document_id == document_id)
            .order_by(DocumentPage.page_number)
        )
        return list(self.session.scalars(query))

    def delete(self, document: Document) -> None:
        """Delete the document; its pages go with it (ON DELETE CASCADE)."""
        self.session.delete(document)
        self.session.flush()

    def replace_pages(self, document: Document, pages: list[DocumentPage]) -> None:
        """Delete the document's stored pages and add these (a re-run starts clean)."""
        self.session.execute(delete(DocumentPage).where(DocumentPage.document_id == document.id))
        self.session.expire(document, ["pages"])
        for page in pages:
            page.document_id = document.id
            self.session.add(page)
