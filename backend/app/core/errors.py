"""Errors that services raise, and how the API turns them into responses.

Services don't know about HTTP. They raise these plain Python exceptions, and
the handlers below translate them into HTTP responses in one place:

- NotFoundError  -> 404  {"detail": "Incident 99 not found"}
- RuleViolation  -> 422  {"detail": [{"type", "loc", "msg", "input"}]}
- RequestRejected -> its own status (409, 413, 415, 422) {"detail": "..."}

The 422 shape matches FastAPI's own validation errors, so the frontend
handles every "invalid input" error the same way, whether Pydantic or one of
our business rules found it.
"""

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse


class NotFoundError(Exception):
    def __init__(self, entity: str, entity_id: object) -> None:
        self.message = f"{entity} {entity_id} not found"
        super().__init__(self.message)


class RuleViolation(Exception):
    """Input that is valid on its own but breaks a business rule
    (e.g. resolved_at before the incident's stored started_at)."""

    def __init__(self, field: str, message: str, value: Any = None) -> None:
        self.field = field
        self.message = message
        self.value = value
        super().__init__(f"{field}: {message}")


class RequestRejected(Exception):
    """A request we refuse for a specific reason, with a matching HTTP status:
    413 too large, 415 wrong file type, 409 duplicate, 422 not text, ..."""

    def __init__(self, status_code: int, message: str) -> None:
        self.status_code = status_code
        self.message = message
        super().__init__(message)


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(NotFoundError)
    def _not_found(_request: Request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={"detail": exc.message})

    @app.exception_handler(RequestRejected)
    def _rejected(_request: Request, exc: RequestRejected) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})

    @app.exception_handler(RuleViolation)
    def _rule_violation(_request: Request, exc: RuleViolation) -> JSONResponse:
        error = {
            "type": "rule_violation",
            "loc": ["body", exc.field],
            "msg": exc.message,
            "input": exc.value,
        }
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            # jsonable_encoder: turns datetimes etc. in "input" into JSON text.
            content=jsonable_encoder({"detail": [error]}),
        )
