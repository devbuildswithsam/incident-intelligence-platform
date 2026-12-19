"""Settings: defaults, validation, secrets kept hidden, and the checks for each provider."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings

DB_ENV_VARS = [
    "APP_ENV",
    "APP_NAME",
    "DATABASE_URL",
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "POSTGRES_DB",
    "POSTGRES_HOST",
    "POSTGRES_PORT",
    "AUDIT_DEFAULT_ACTOR",
    "EMBEDDING_PROVIDER",
    "EMBEDDING_BASE_URL",
    "EMBEDDING_MODEL",
    "EMBEDDING_MODEL_VERSION",
    "EMBEDDING_API_KEY",
    "EMBEDDING_DIMENSION",
    "CHUNK_SIZE_CHARS",
    "CHUNK_OVERLAP_CHARS",
    "RAG_TOP_K",
]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test here from a clean environment (CI sets DATABASE_URL)."""
    for name in DB_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def make_settings() -> Settings:
    return Settings(_env_file=None)  # ignore any local .env file


def test_settings_defaults() -> None:
    settings = make_settings()

    assert settings.app_name == "Incident Intelligence"
    assert settings.app_env == "development"


def test_settings_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "test")

    assert make_settings().app_env == "test"


def test_empty_settings_fall_back_to_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    # A fresh copy of .env.example has empty values like `APP_ENV=`.
    monkeypatch.setenv("APP_ENV", "")
    monkeypatch.setenv("POSTGRES_USER", "")

    settings = make_settings()

    assert settings.app_env == "development"
    assert settings.postgres_user == "incident_intel"


def test_database_url_built_from_postgres_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POSTGRES_USER", "alice")
    monkeypatch.setenv("POSTGRES_PASSWORD", "p@ss:word/1")  # special characters
    monkeypatch.setenv("POSTGRES_DB", "ops")
    monkeypatch.setenv("POSTGRES_HOST", "db")

    url = make_settings().sqlalchemy_database_url

    assert url.drivername == "postgresql+psycopg"
    assert (url.username, url.password, url.host, url.port, url.database) == (
        "alice",
        "p@ss:word/1",
        "db",
        5432,
        "ops",
    )


def test_database_url_takes_priority(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@dbhost:6543/prod")
    monkeypatch.setenv("POSTGRES_HOST", "ignored")

    url = make_settings().sqlalchemy_database_url

    assert url.host == "dbhost"
    assert url.port == 6543


def test_plain_postgresql_url_uses_psycopg_driver(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@dbhost/ops")

    assert make_settings().sqlalchemy_database_url.drivername == "postgresql+psycopg"


def test_password_is_hidden_when_printed() -> None:
    assert "incident_intel" not in repr(make_settings().postgres_password)


def test_production_requires_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")

    with pytest.raises(ValidationError, match="DATABASE_URL must be set"):
        make_settings()


def test_audit_actor_default_and_override(monkeypatch: pytest.MonkeyPatch) -> None:
    assert make_settings().audit_default_actor == "local-engineer"

    monkeypatch.setenv("AUDIT_DEFAULT_ACTOR", "ops-team")
    assert make_settings().audit_default_actor == "ops-team"


def test_production_with_database_url_is_valid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@dbhost/ops")

    assert make_settings().app_env == "production"


# --- Knowledge base settings (OPS-37, ADR 0011) ------------------------------


def test_embedding_and_chunking_defaults() -> None:
    settings = make_settings()

    assert settings.embedding_provider == "mock"
    assert settings.embedding_dimension == 384
    assert settings.embedding_batch_size == 32
    assert (settings.chunk_size_chars, settings.chunk_overlap_chars) == (1200, 200)
    assert settings.rag_top_k == 5
    assert settings.chunking_version == "md-headings-v1:1200:200"
    assert settings.embedding_identity == {
        "provider": "mock",
        "model": "mock-hash",
        "model_version": "1",
        "dimension": 384,
        "chunking_version": "md-headings-v1:1200:200",
    }


def test_embedding_fingerprint_is_stable() -> None:
    fingerprint = make_settings().embedding_fingerprint

    assert len(fingerprint) == 16
    assert fingerprint == make_settings().embedding_fingerprint


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("EMBEDDING_DIMENSION", "768"),
        ("CHUNK_SIZE_CHARS", "1000"),
        ("CHUNK_OVERLAP_CHARS", "100"),
        ("EMBEDDING_MODEL_VERSION", "2"),
    ],
)
def test_embedding_fingerprint_changes_with_any_part(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    before = make_settings().embedding_fingerprint
    monkeypatch.setenv(name, value)

    assert make_settings().embedding_fingerprint != before


def test_openai_compatible_embeddings_use_the_api_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EMBEDDING_PROVIDER", "openai_compatible")
    monkeypatch.setenv("EMBEDDING_BASE_URL", "http://localhost:11434/v1")
    monkeypatch.setenv("EMBEDDING_MODEL", "nomic-embed-text")
    monkeypatch.setenv("EMBEDDING_DIMENSION", "768")
    monkeypatch.setenv("EMBEDDING_API_KEY", "not-part-of-the-fingerprint")

    identity = make_settings().embedding_identity

    assert identity["provider"] == "localhost"
    assert identity["model"] == "nomic-embed-text"
    assert identity["dimension"] == 768
    assert "not-part-of-the-fingerprint" not in str(identity)


def test_openai_compatible_embeddings_need_url_and_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EMBEDDING_PROVIDER", "openai_compatible")

    with pytest.raises(ValidationError, match="EMBEDDING_BASE_URL and EMBEDDING_MODEL"):
        make_settings()


def test_chunk_overlap_must_be_at_most_half_the_size(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHUNK_SIZE_CHARS", "400")
    monkeypatch.setenv("CHUNK_OVERLAP_CHARS", "300")

    with pytest.raises(ValidationError, match="CHUNK_OVERLAP_CHARS"):
        make_settings()


def test_embedding_dimension_allows_large_models_but_has_a_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "EMBEDDING_DIMENSION", "3072"
    )  # fine in Qdrant (pgvector HNSW stopped at 2000)
    assert make_settings().embedding_dimension == 3072

    monkeypatch.setenv("EMBEDDING_DIMENSION", "9000")
    with pytest.raises(ValidationError):
        make_settings()


@pytest.mark.parametrize("url", ["qdrant:6333", "ftp://qdrant", "http://has space"])
def test_qdrant_url_must_be_http_or_in_memory(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv("QDRANT_URL", url)
    with pytest.raises(ValidationError, match="qdrant_url"):
        make_settings()
