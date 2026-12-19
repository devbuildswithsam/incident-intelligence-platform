"""Application settings, read from environment variables.

pydantic-settings looks for each field in this order:
  1. a real environment variable (e.g. APP_ENV=production)
  2. a line in the .env file
  3. the default written below

Field names map to UPPER_CASE variables: `app_env` <- `APP_ENV`.
Never hard-code secrets or URLs anywhere else. Add them here as settings.
"""

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Self
from urllib.parse import urlparse

from pydantic import BaseModel, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

# Version of the chunking rules (ADR 0011). Bump it whenever the chunker's
# behaviour changes: the embedding fingerprint changes and re-embedding runs.
CHUNKING_STRATEGY_VERSION = "md-headings-v1"
# The built-in hashing embedder's name and version. Bump the version if its
# algorithm changes.
MOCK_EMBEDDING_MODEL = "mock-hash"
MOCK_EMBEDDING_VERSION = "1"
FASTEMBED_DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"


# The built-in integrations (ADR 0016). Their names are reserved: an MCP
# server can't use them, because both kinds of call share one call log.
JIRA_PROJECT_KEY = re.compile(r"^[A-Z][A-Z0-9_]{1,9}$")
INTEGRATION_NAMES = ("jira", "grafana", "crm")
# CRM reference patterns run in Postgres and Python: only what both read alike.
CRM_PATTERN = re.compile(r"[A-Za-z0-9_\-\[\]{},|]{1,80}")


class RedactionRuleSetting(BaseModel):
    """A custom redaction rule. Checked at startup, so a typo fails fast."""

    name: str
    pattern: str

    @model_validator(mode="after")
    def _valid_rule(self) -> Self:
        # Imported here: the redaction module is the one place that knows the rules.
        from app.preprocessing.redaction import custom_rule

        custom_rule(self.name, self.pattern)  # raises ValueError if invalid
        return self


class LlmPrice(BaseModel):
    """Price of one model, in USD per million tokens."""

    input: float = Field(ge=0)
    output: float = Field(ge=0)


# The values an investigation fills into a tool's arguments (OPS-71): an
# argument written as "{affected_system}" gets the incident's affected system.
INVESTIGATION_PLACEHOLDERS = ("{affected_system}", "{started_at}", "{incident_ref}")


class InvestigationToolCall(BaseModel):
    """One read tool an investigation calls (OPS-71), with its arguments.

    String arguments may contain the placeholders above. Incident Intelligence's code
    builds the call; the model never chooses tools or arguments (ADR 0015).
    """

    tool: str = Field(min_length=1)
    arguments: dict[str, Any] = Field(default_factory=dict)


class McpServerSetting(BaseModel):
    """An external MCP server Incident Intelligence may call (OPS-70, ADR 0015).

    Only tools listed under `read_tools` or `write_tools` can ever be called,
    whatever the server offers. Write tools only through an approved action.
    """

    name: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,49}$")
    url: str | None = None  # streamable HTTP, e.g. http://mcp-monitoring:8002/mcp
    command: list[str] | None = None  # or stdio: the command that starts it
    read_tools: list[str] = Field(default_factory=list)
    write_tools: list[str] = Field(default_factory=list)
    # What an investigation asks this server (OPS-71). Read tools only.
    investigation_calls: list[InvestigationToolCall] = Field(default_factory=list)

    @model_validator(mode="after")
    def _valid_server(self) -> Self:
        if bool(self.url) == bool(self.command):
            raise ValueError(f"MCP server {self.name!r}: give either url or command.")
        for call in self.investigation_calls:
            if call.tool not in self.read_tools:
                raise ValueError(
                    f"MCP server {self.name!r}: investigation_calls may only use read_tools "
                    f"({call.tool!r} isn't one)."
                )
        both = set(self.read_tools) & set(self.write_tools)
        if both:
            raise ValueError(
                f"MCP server {self.name!r}: {sorted(both)} can't be both read and write tools."
            )
        return self


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # Look for .env in the current folder and in the repo root, so it works
        # whether you start the app from backend/ or from the project root.
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        # .env holds settings for other tools too (e.g. Docker Compose);
        # ignore the ones this class doesn't define instead of failing.
        extra="ignore",
        # Treat `APP_ENV=` (empty, as copied from .env.example) as "not set",
        # so the default is used instead of failing validation.
        env_ignore_empty=True,
    )

    # --- App ---------------------------------------------------------------
    app_name: str = "Incident Intelligence"
    app_env: Literal["development", "test", "production"] = "development"

    # --- Database ----------------------------------------------------------
    # Option A: one full URL, e.g. postgresql+psycopg://user:pass@host:5432/db
    # A secret: the URL usually holds the password, so it must not show up
    # in repr(settings) or an error message (OPS-89).
    database_url: SecretStr | None = None

    # Option B (local development): the same parts docker-compose.yml uses.
    # These defaults only work against the local Docker database. In
    # production DATABASE_URL is required (see the check below).
    postgres_user: str = "incident_intel"
    postgres_password: SecretStr = SecretStr("incident_intel")  # SecretStr: hidden when printed
    postgres_db: str = "incident_intel"
    # 127.0.0.1, not "localhost": docker-compose.yml publishes the port on IPv4
    # only, and "localhost" would also try IPv6 (::1) first, doubling the wait
    # when the database is down (about 2s per address on Windows).
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5432

    # Fail fast instead of hanging when the database is unreachable.
    db_connect_timeout_seconds: int = 2

    # --- Audit log ---------------------------------------------------------
    # Name recorded as the "actor" of a change when nobody is signed in (auth
    # off, scripts, the worker for jobs queued with auth off).
    audit_default_actor: str = Field(default="local-engineer", min_length=1, max_length=100)

    # --- Sign-in (OPS-85, ADR 0017) -----------------------------------------
    # true: every /api route except health, login and the Grafana webhook needs
    # a signed-in user (the default from OPS-87). false: the API is open to
    # anyone who can reach it (the pre-P8 behaviour; only for a private demo).
    auth_enabled: bool = True
    # How long a sign-in lasts before the user must sign in again (the
    # lifetime of a refresh token; every refresh starts it again, IIAPP-6).
    auth_session_hours: int = Field(default=12, ge=1, le=24 * 30)
    # IIAPP-6, ADR 0026: the browser's access token is a JWT (HS256) valid this
    # many minutes; the UI renews it with the refresh token.
    auth_access_minutes: int = Field(default=15, ge=1, le=60)
    # The key that signs access tokens. At least 32 characters; generate one
    # with: python -c "import secrets; print(secrets.token_urlsafe(48))".
    # Unset: a random key per process (fine for one dev process; everyone signs
    # in again after a restart). Required with APP_ENV=production.
    auth_jwt_secret: SecretStr | None = Field(default=None, min_length=32)
    # Send the session cookie only over HTTPS. Turn on when Incident Intelligence is served
    # over HTTPS (behind a reverse proxy); plain http://localhost needs false.
    auth_cookie_secure: bool = False
    # Failed sign-ins allowed per email (and per client address) in the window,
    # before further attempts get 429 until the window passes.
    auth_max_failed_logins: int = Field(default=5, ge=1, le=100)
    auth_lockout_minutes: int = Field(default=15, ge=1, le=24 * 60)
    # Behind a reverse proxy every request seems to come from the proxy. With
    # true, the client address is read from the X-Real-IP header, which the
    # proxy must overwrite (the frontend's nginx does). Docker Compose sets it.
    auth_trust_x_real_ip: bool = False
    # The first admin, created at start-up when auth is on and no user exists
    # yet. Remove the password from .env afterwards (it's only read then).
    first_admin_email: str | None = Field(default=None, max_length=100)
    first_admin_password: SecretStr | None = None

    # --- Sample data -------------------------------------------------------
    # Folder with the synthetic sample data (sample_data/ in the repo root).
    # The default works both from a checkout (backend/app/core/config.py ->
    # repo root) and in the Docker image (/app/app/core/config.py -> /), where
    # docker-compose.yml mounts the folder at /sample_data.
    sample_data_dir: Path = Path(__file__).resolve().parents[3] / "sample_data"

    # --- Evaluation (OPS-34) ------------------------------------------------
    # Folder with the evaluation set (evaluation/ in the repo root); the
    # scenarios are in its scenarios/ subfolder.
    evaluation_dir: Path = Path(__file__).resolve().parents[3] / "evaluation"

    # --- Log uploads -------------------------------------------------------
    # Folder for uploaded log files, one subfolder per incident. Default: the
    # repo's uploads/ (git-ignored). docker-compose.yml uses a volume instead.
    upload_dir: Path = Path(__file__).resolve().parents[3] / "uploads"
    # Largest accepted log file, in bytes. Default 20 MB.
    log_upload_max_bytes: int = Field(default=20 * 1024 * 1024, gt=0)

    # --- Knowledge base documents (OPS-38) -----------------------------------
    # Uploaded documents (PDF, TXT, Markdown) are stored in upload_dir/documents/.
    # Largest accepted document, in bytes. Default 20 MB.
    document_upload_max_bytes: int = Field(default=20 * 1024 * 1024, gt=0)
    # PDFs with more pages are refused by ingestion (protects the worker).
    document_max_pages: int = Field(default=500, ge=1, le=10_000)

    # --- Redaction ---------------------------------------------------------
    # Redaction always runs before text goes to an LLM or embedding provider;
    # there is deliberately no setting to turn it off.
    # Also replace IPv4 addresses? Off by default: IPs are often the evidence.
    redaction_redact_ips: bool = False
    # Extra rules, as JSON: [{"name": "EMPLOYEE_ID", "pattern": "\\bEMP-\\d{6}\\b"}]
    redaction_custom_rules: list[RedactionRuleSetting] = Field(default_factory=list)

    # --- Evidence summary --------------------------------------------------
    # Largest evidence summary (the pack sent to the LLM from P3), in
    # characters. Roughly 4 characters per token: 12,000 is about 3,000 tokens.
    evidence_summary_max_chars: int = Field(default=12_000, ge=2_000, le=200_000)

    # --- LLM: chat models through LangChain (IIAPP-2, ADR 0019) ----------------
    # "mock" needs no key or network: a built-in fake chat model that answers in
    # the right format. groq / gemini use GROQ_API_KEY / GOOGLE_API_KEY (below);
    # ollama talks to a local Ollama server (OLLAMA_BASE_URL).
    llm_provider: Literal["mock", "groq", "gemini", "ollama"] = "mock"
    llm_model: str | None = Field(default=None, max_length=200)
    # Ollama's address; empty = the Ollama client's default (http://localhost:11434).
    # In Docker use http://host.docker.internal:11434.
    ollama_base_url: str | None = None
    # How the model is asked for structured output. Empty = the provider's
    # default (Groq: function_calling; Gemini, Ollama: json_schema).
    llm_structured_output: Literal["function_calling", "json_schema", "json_mode"] | None = None
    llm_timeout_seconds: float = Field(default=60, gt=0, le=600)
    # Extra attempts after a rate limit (429), server error (5xx) or timeout,
    # with exponential backoff (1 s, 2 s, 4 s ...).
    llm_max_retries: int = Field(default=2, ge=0, le=5)
    # A second model that answers when the first one still fails after its
    # retries (for example a local Ollama when a free tier says 429). Both or neither.
    llm_fallback_provider: Literal["groq", "gemini", "ollama"] | None = None
    llm_fallback_model: str | None = Field(default=None, max_length=200)
    llm_temperature: float = Field(default=0.0, ge=0, le=2)
    llm_max_output_tokens: int = Field(default=4096, ge=256, le=65_536)
    # Prices to estimate cost, in USD per million tokens, by model name:
    # {"llama-3.3-70b-versatile": {"input": 0.59, "output": 0.79}}. Free tiers
    # and unknown models count as 0.
    llm_prices: dict[str, LlmPrice] = Field(default_factory=dict)

    # --- Background jobs (ADR 0009) ------------------------------------------
    # "worker": jobs wait in the jobs table until the worker process
    # (python -m app.jobs.worker) runs them. "inline": run them at once,
    # inside the request; for tests and quick experiments only.
    job_execution: Literal["worker", "inline"] = "worker"
    # How often an idle worker checks for new jobs, in seconds.
    job_poll_seconds: float = Field(default=1.0, gt=0, le=60)
    # A running job whose heartbeat is older than this (seconds) is treated as
    # interrupted when a worker starts, and marked failed so it can be retried.
    job_stale_seconds: int = Field(default=600, ge=30)
    # Worker heartbeat (OPS-58): when set, the worker touches this file every
    # time round its loop, and `python -m app.jobs.healthcheck` reports it
    # healthy while the file is fresh. Off by default; docker-compose.yml sets
    # it for the worker container's healthcheck.
    worker_heartbeat_file: Path | None = None
    # The heartbeat may be at most this old (seconds). The worker only touches
    # it between jobs, so keep this longer than your longest job: the default
    # is longer than JOB_STALE_SECONDS' default.
    worker_heartbeat_max_age_seconds: int = Field(default=900, ge=5)

    # --- Knowledge base: embeddings and chunking (ADR 0011) -----------------
    # "mock" is a built-in hashing embedder: no download, no network, the same
    # vectors on every machine (keyword-level similarity only). For real
    # semantic search: "fastembed" runs a small local model on the CPU (free,
    # no key; the model is downloaded once, ADR 0023), or "openai_compatible",
    # e.g. a local Ollama with nomic-embed-text (base URL
    # http://localhost:11434/v1, dimension 768) or a hosted API.
    embedding_provider: Literal["mock", "fastembed", "openai_compatible"] = "mock"
    embedding_base_url: str | None = None
    # Empty with "fastembed": BAAI/bge-small-en-v1.5 (384 dimensions).
    embedding_model: str | None = None
    # Where FastEmbed keeps its downloaded models. Empty: its own default folder.
    fastembed_cache_dir: str | None = None
    # Optional: hosted APIs rarely report a version. Set it by hand to make a
    # silent model update trigger re-embedding.
    embedding_model_version: str | None = None
    # Not needed for a local Ollama. Kept on the backend only, never logged.
    embedding_api_key: SecretStr | None = None
    # Must match what the model returns (Qdrant allows larger; 8192 covers common models).
    embedding_dimension: int = Field(default=384, ge=8, le=8192)
    embedding_batch_size: int = Field(default=32, ge=1, le=512)
    embedding_timeout_seconds: float = Field(default=30, gt=0, le=600)
    embedding_max_retries: int = Field(default=2, ge=0, le=5)
    # Chunks are measured in characters (about 4 per token): 1200 ~ 300 tokens.
    chunk_size_chars: int = Field(default=1200, ge=200, le=8000)
    # Text repeated from the end of the previous chunk in the same section.
    chunk_overlap_chars: int = Field(default=200, ge=0, le=2000)
    # How chunks are found (IIAPP-4, ADR 0024). "hybrid": by meaning (dense
    # vectors) and by exact words (sparse BM25), merged with Reciprocal Rank
    # Fusion; "dense": by meaning only (IIAPP-3).
    retrieval_mode: Literal["dense", "hybrid"] = "hybrid"
    # Multi-query: also search with each informative line of the search text
    # (an incident's title, description, top errors), fused with the rest. Off
    # by default: on the evaluation set it lowered document recall@3 (ADR 0024).
    retrieval_multi_query: bool = False
    retrieval_max_queries: int = Field(default=4, ge=1, le=8)
    # How many candidates each vector search returns before fusion and re-ranking.
    retrieval_candidates: int = Field(default=20, ge=5, le=200)
    # Re-rank the candidates with a local cross-encoder: none | fastembed
    # (downloads ~80 MB once into FASTEMBED_CACHE_DIR).
    reranker: Literal["none", "fastembed"] = "none"
    reranker_model: str = Field(default="Xenova/ms-marco-MiniLM-L-6-v2", min_length=1)
    # How many chunks a knowledge search returns.
    rag_top_k: int = Field(default=5, ge=1, le=50)
    # When is a chunk relevant enough to answer from (OPS-40)? Both must hold:
    # 1. its cosine similarity to the question is at least RAG_MIN_SCORE, and
    # 2. it contains at least RAG_MIN_KEYWORD_COVERAGE (a share, 0 to 1) of the
    #    question's content words (filler words like "how" or "the" don't count).
    # If no chunk passes, /api/knowledge/ask says "insufficient evidence"
    # instead of guessing. The defaults suit the keyword-level mock embedder.
    # With a real model (e.g. nomic-embed-text) set the coverage to 0, so
    # synonyms still match, and raise the score (start near 0.5; the search
    # endpoint shows the scores your questions get).
    rag_min_score: float = Field(default=0.08, ge=-1, le=1)
    rag_min_keyword_coverage: float = Field(default=0.6, ge=0, le=1)

    # --- Similar incidents (OPS-41, ADR 0011 section 9) ----------------------
    # How many similar incidents GET /api/incidents/{id}/similar returns.
    similar_incidents_top_k: int = Field(default=5, ge=1, le=20)
    # The lowest cosine similarity an incident needs to be listed. No keyword
    # check here (unlike knowledge questions): two incidents with the same
    # cause are often told in different words. The default suits the
    # keyword-level mock embedder, whose scores are small (on the sample
    # incidents the best real match scores 0.16 and unrelated pairs mostly
    # below 0.05); with a real model start near 0.5.
    similar_incidents_min_score: float = Field(default=0.05, ge=-1, le=1)
    # Added to the score of an incident that has a validated resolution, so a
    # past incident that says how it was fixed ranks above an about equally
    # similar one that doesn't. 0 turns the boost off. Keep it small next to
    # the scores your embedder gives (0.05 for the mock; ~0.03 with a real model).
    similar_incidents_resolution_boost: float = Field(default=0.05, ge=0, le=1)
    # Re-embed an incident in the background (an `embed_incident` job) when its
    # text, error groups, confirmed root cause or validated resolution change.
    # Turn off to index only with `python -m app.scripts.embed_incidents`.
    similar_incidents_auto_embed: bool = True

    # --- Knowledge inside investigations (OPS-42, ADR 0013) -------------------
    # The RCA prompt new investigations use. rca_v2 (the default) also gets the
    # knowledge base passages and similar past incidents found for the
    # incident; rca_v1 sees only the log evidence. Kept selectable so the
    # evaluation can compare the two.
    rca_prompt_version: Literal["rca_v1", "rca_v2"] = "rca_v2"
    # The largest share of EVIDENCE_SUMMARY_MAX_CHARS that retrieved passages
    # and incidents may take. The log evidence keeps the rest (and any part of
    # this share retrieval doesn't use). 0 turns retrieval off.
    investigation_retrieval_share: float = Field(default=0.3, ge=0, le=0.5)
    # At most this many knowledge base passages and similar incidents per
    # investigation (fewer if they don't fit the share above).
    investigation_rag_top_k: int = Field(default=3, ge=1, le=20)
    investigation_similar_top_k: int = Field(default=3, ge=1, le=20)
    # The lowest cosine score a passage needs to go into an investigation's
    # evidence. No keyword-coverage check here (unlike RAG_MIN_KEYWORD_COVERAGE
    # for questions): the search text is built from the incident and its error
    # templates, so it is long and no passage contains most of its words.
    # Measured with the mock embedder on the 16 evaluation scenarios: relevant
    # SOP passages scored 0.17 to 0.35, unrelated ones up to 0.15. With a real
    # model start near 0.5.
    investigation_rag_min_score: float = Field(default=0.15, ge=-1, le=1)
    # The lowest similarity (before the resolution boost) a past incident needs
    # to go into an investigation's evidence. Stricter than
    # SIMILAR_INCIDENTS_MIN_SCORE (a list an engineer browses): a weak match
    # in the model's evidence is noise. Measured with the mock: related
    # incidents 0.17 to 0.62, unrelated ones up to 0.16. With a real model
    # start near 0.6.
    investigation_similar_min_score: float = Field(default=0.16, ge=-1, le=1)
    # OPS-63: a weak first report (an unsupported claim, or a citation score
    # below the minimum) gets one second pass: more targeted log lines and one
    # more model call. Never more than one, so the cost is capped: at most one
    # extra model call per investigation (none for a well-supported report).
    investigation_second_pass: bool = True
    investigation_second_pass_min_citation_score: float = Field(default=0.8, ge=0, le=1)
    # OPS-64: when the evidence check finds gaps (thin evidence), the
    # investigation stops and asks the engineer: upload the missing evidence,
    # or continue without it. Nobody answering within the timeout means
    # "continue without", so an investigation never waits forever.
    investigation_ask_engineer: bool = True
    investigation_question_timeout_minutes: int = Field(default=60, ge=1, le=10_080)

    # --- The investigation graph (IIAPP-5, ADR 0025) ------------------------
    # Where LangGraph keeps an investigation's state between steps, so a paused
    # or failed one continues after a restart: postgres (the app's database)
    # or memory (this process only: tests and the evaluation).
    investigation_checkpointer: Literal["postgres", "memory"] = "postgres"
    # Limits per investigation run (brief 7.2, unbounded consumption): at most
    # this many graph steps, this long running (waiting for an answer doesn't
    # count), and this many model tokens (in + out) over all of its model calls.
    # Near the budget the second pass is skipped; past it, no more model calls.
    investigation_max_steps: int = Field(default=25, ge=12, le=200)
    investigation_timeout_seconds: int = Field(default=900, ge=10, le=86_400)
    investigation_token_budget: int = Field(default=50_000, ge=1_000, le=2_000_000)

    # --- Incident Intelligence's own MCP server (OPS-68, ADR 0015) ------------------------
    # Read-only tools for other AI clients: `python -m app.mcp.server` (stdio)
    # or `--http` (needs an API token when sign-in is on, OPS-88). Keep the
    # host on 127.0.0.1.
    mcp_server_host: str = "127.0.0.1"
    mcp_server_port: int = Field(default=8001, ge=1, le=65_535)
    # Extra Host headers the HTTP server accepts, comma-separated (DNS-rebinding
    # protection). Docker Compose adds the service name, e.g. "mcp:*".
    mcp_server_allowed_hosts: str = ""
    # The audit log's actor for calls made through the MCP server.
    mcp_server_actor: str = Field(default="mcp-client", min_length=1, max_length=100)

    # --- External MCP servers Incident Intelligence calls (OPS-70, ADR 0015) --------------
    # A JSON list. Each server: a name, a url (or a stdio command) and the
    # tools Incident Intelligence may use, classed as read or write. Unlisted tools can't be
    # called; write tools only through an approved action (OPS-72). Empty: no
    # external tools at all (the default, and how the evaluation runs). Example:
    # [{"name": "monitoring", "url": "http://mcp-monitoring:8002/mcp",
    #   "read_tools": ["recent_deployments", "service_metrics", "open_alerts"],
    #   "write_tools": ["acknowledge_alert"]}]
    mcp_servers: list[McpServerSetting] = Field(default_factory=list)
    # Connect, call and disconnect must fit in this time (seconds).
    mcp_call_timeout_seconds: float = Field(default=15, gt=0, le=300)
    # A tool's answer is shortened to this many characters before it is
    # redacted, stored and (OPS-71) shown to the model.
    mcp_result_max_chars: int = Field(default=6000, ge=200, le=100_000)
    # OPS-71: investigations call the servers' `investigation_calls` and give
    # the (redacted) answers to the model as evidence, EV-TOOL-<id>. They take
    # at most this share of EVIDENCE_SUMMARY_MAX_CHARS; the logs get the rest.
    investigation_external_tools: bool = True
    investigation_tools_share: float = Field(default=0.25, ge=0, le=0.6)

    # --- Integrations: Jira, Grafana, CRM (P7, ADR 0016) ----------------------
    # One mode per system: "off" (the default: nothing is called, as in
    # v0.3.0), "mock" (fictional data, no account; Docker Compose uses it) or
    # "real" (needs the system's URL and credentials below; if any is missing,
    # System status says "not configured" and the system is treated as off).
    jira_adapter: Literal["off", "mock", "real"] = "off"
    grafana_adapter: Literal["off", "mock", "real"] = "off"
    crm_adapter: Literal["off", "mock", "real"] = "off"
    # Every request to a real system must answer within this time (seconds).
    integration_timeout_seconds: float = Field(default=10, gt=0, le=120)
    # Jira Cloud (OPS-76, OPS-77). Use a test project, never a real backlog.
    jira_url: str | None = None  # e.g. https://your-site.atlassian.net
    jira_email: str | None = None
    jira_api_token: SecretStr | None = None
    # Only these projects are ever searched (JSON list, e.g. ["OPSDEMO"]).
    jira_projects: list[str] = Field(default_factory=list)
    # Approved defects are created here; it must be one of JIRA_PROJECTS.
    jira_defect_project: str | None = None
    # The issue type approved defects are created as (it must exist in that project).
    jira_defect_issue_type: str = Field(default="Bug", min_length=1, max_length=50)
    # Related-issue searches look back this many days before the incident.
    jira_lookback_days: int = Field(default=365, ge=1, le=3650)
    # At most this many issues per search.
    jira_max_results: int = Field(default=3, ge=1, le=20)
    # Grafana (OPS-78 to OPS-80). A Viewer service account token is enough.
    grafana_url: str | None = None  # e.g. http://grafana:3000
    grafana_token: SecretStr | None = None
    # OPS-79: the dashboard whose panels give the metrics, the dashboard variable
    # that holds the service, and names that differ in Grafana ({"Retail POS
    # application": "pos-app"}; otherwise the affected system as a slug).
    grafana_dashboard_uid: str | None = Field(default=None, max_length=100)
    grafana_service_variable: str = Field(
        default="service", pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,49}$"
    )
    grafana_service_aliases: dict[str, str] = Field(default_factory=dict)
    # OPS-80: alerts open incidents. The webhook, POST
    # /api/integrations/grafana/webhook, is off until this secret is set;
    # Grafana's contact point sends it as "Authorization: Bearer <secret>".
    grafana_webhook_secret: SecretStr | None = None
    # The alert label that names the affected system, and the priority of an
    # alert without a "priority" or known "severity" label.
    grafana_alert_service_label: str = Field(default="service", min_length=1, max_length=100)
    grafana_alert_default_priority: Literal["P1", "P2", "P3", "P4"] = "P2"
    # Polling instead of (or as well as) the webhook, when Grafana can't reach
    # Incident Intelligence: the worker asks Grafana for firing alerts every this many
    # seconds. 0 = off (the default). Needs GRAFANA_ADAPTER=real.
    grafana_poll_seconds: int = Field(default=0, ge=0, le=86_400)
    # CRM (OPS-81, OPS-82). Answers carry only these fields (JSON list); names,
    # emails, phones, addresses and card numbers are dropped even if listed.
    crm_fields: list[str] = Field(
        default_factory=lambda: [
            "id",
            "customer_id",
            "order_id",
            "segment",
            "tier",
            "region",
            "account_status",
            "customer_since",
            "created_at",
            "time",
            "channel",
            "store",
            "status",
            "total",
            "amount",
            "currency",
            "method",
            "failure_reason",
        ]
    )
    # What an order / customer reference looks like, found in the incident's
    # title, description and logs. Simple patterns only (letters, digits,
    # - _ [ ] { } , |), because both Postgres and Python run them.
    crm_order_pattern: str = Field(default="ORD-[0-9]{5,10}", max_length=80)
    crm_customer_pattern: str = Field(default="CUST-[0-9]{3,10}", max_length=80)
    # At most this many lookups per incident.
    crm_max_references: int = Field(default=3, ge=1, le=10)
    # HubSpot free CRM (OPS-82): a private app token with read scopes only
    # (crm.objects.companies.read, crm.objects.deals.read,
    # crm.objects.contacts.read). Orders are deals whose HUBSPOT_ORDER_PROPERTY
    # equals the reference; customers are companies whose
    # HUBSPOT_CUSTOMER_PROPERTY does.
    hubspot_token: SecretStr | None = None
    hubspot_url: str = "https://api.hubapi.com"
    hubspot_order_property: str = Field(default="dealname", pattern=r"^[a-z][a-z0-9_]{0,99}$")
    hubspot_customer_property: str = Field(default="name", pattern=r"^[a-z][a-z0-9_]{0,99}$")

    # --- Observability (OPS-91, ADR 0018) ---------------------------------------
    # "text" (readable, the default) or "json" (one JSON object per line, for
    # log collectors). Every line carries the request ID.
    log_format: Literal["text", "json"] = "text"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # GET /api/metrics (Prometheus text) is for admins; a scraper can send
    # "Authorization: Bearer <METRICS_TOKEN>" instead. Unset: admins only.
    metrics_token: SecretStr | None = None

    # --- Incident Intelligence: new layers (IIAPP-1, ADRs 0019-0022) -----------
    # Each is wired up by the story named next to it.
    #
    # Hosted model providers for LangChain (IIAPP-2). LangChain's own variable
    # names, so the same .env works for its integrations. Empty: not used.
    groq_api_key: SecretStr | None = None
    google_api_key: SecretStr | None = None
    # LangSmith tracing (IIAPP-2, ADR 0021). Off by default; when on, only a
    # sample of runs is traced (multi-agent runs make many traces and the free
    # plan has a monthly limit). Only redacted text ever reaches a trace.
    langsmith_tracing: bool = False
    langsmith_api_key: SecretStr | None = None
    langsmith_project: str = Field(default="incident-intelligence", min_length=1, max_length=100)
    # Only for an EU workspace or self-hosted LangSmith; empty = the SDK default.
    langsmith_endpoint: str | None = None
    langsmith_tracing_sampling_rate: float = Field(default=1.0, ge=0, le=1)
    # Qdrant vector database (IIAPP-3, ADR 0020). Holds vectors + payload only;
    # Postgres stays the source of truth. API key: empty for the local container.
    # ":memory:" runs an in-process Qdrant (the tests; nothing is kept).
    qdrant_url: str = Field(default="http://127.0.0.1:6333", pattern=r"^(https?://\S+|:memory:)$")
    qdrant_api_key: SecretStr | None = None
    qdrant_collection_prefix: str = Field(
        default="incident_intelligence", pattern=r"^[a-z][a-z0-9_]{0,40}$"
    )
    qdrant_timeout_seconds: float = Field(default=10, gt=0, le=120)
    # Investigation agents (IIAPP-5, IIAPP-7, ADR 0027). "single": one LangGraph
    # graph like v1's pipeline; "multi": a supervisor and specialist agents.
    # Both are capped by INVESTIGATION_MAX_STEPS and the other limits above.
    agent_mode: Literal["single", "multi"] = "single"
    # Guardrails (IIAPP-8, ADR 0028): AI requests (start an investigation, ask
    # the knowledge base) per signed-in user per minute; 0 = no limit.
    ai_rate_limit_per_minute: int = Field(default=20, ge=0, le=1000)
    # Evaluation judge for Ragas and the RCA judge (IIAPP-9, ADR 0022). "mock"
    # (free, offline) by default: Ragas's LLM metrics are then "n/a" and the
    # RCA judge agrees with nothing; "ollama" for a free local model.
    eval_judge_provider: Literal["mock", "ollama", "groq", "gemini"] = "mock"
    eval_judge_model: str | None = None

    @model_validator(mode="after")
    def _unique_mcp_server_names(self) -> Self:
        names = [server.name for server in self.mcp_servers]
        if len(names) != len(set(names)):
            raise ValueError("MCP_SERVERS: every server needs its own name.")
        reserved = sorted(set(names) & set(INTEGRATION_NAMES))
        if reserved:
            raise ValueError(
                f"MCP_SERVERS: {', '.join(reserved)} is the name of a built-in "
                "integration (ADR 0016); choose another name."
            )
        bad_keys = [key for key in self.jira_projects if not JIRA_PROJECT_KEY.match(key)]
        if bad_keys:
            raise ValueError(
                f"JIRA_PROJECTS: {bad_keys} aren't Jira project keys (capitals and digits, "
                "e.g. OPSDEMO)."
            )
        if self.jira_defect_project and self.jira_defect_project not in self.jira_projects:
            raise ValueError("JIRA_DEFECT_PROJECT must be one of JIRA_PROJECTS.")
        for name in ("crm_order_pattern", "crm_customer_pattern"):
            if not CRM_PATTERN.fullmatch(getattr(self, name)):
                raise ValueError(
                    f"{name.upper()}: use letters, digits and - _ [ ] {{ }} , | only, "
                    "e.g. ORD-[0-9]{5,10}."
                )
        secret = self.grafana_webhook_secret
        if secret is not None and len(secret.get_secret_value()) < 16:
            raise ValueError("GRAFANA_WEBHOOK_SECRET: use at least 16 characters.")
        if 0 < self.grafana_poll_seconds < 30:
            raise ValueError("GRAFANA_POLL_SECONDS: 0 (off) or at least 30.")
        return self

    @model_validator(mode="after")
    def _check_embedding_settings(self) -> Self:
        if self.embedding_provider == "openai_compatible" and not (
            self.embedding_base_url and self.embedding_model
        ):
            raise ValueError(
                "EMBEDDING_BASE_URL and EMBEDDING_MODEL must be set when "
                "EMBEDDING_PROVIDER=openai_compatible."
            )
        if self.chunk_overlap_chars * 2 > self.chunk_size_chars:
            raise ValueError("CHUNK_OVERLAP_CHARS must be at most half of CHUNK_SIZE_CHARS.")
        return self

    @property
    def chunking_version(self) -> str:
        """The chunking rules plus their sizes, e.g. "md-headings-v1:1200:200"."""
        return f"{CHUNKING_STRATEGY_VERSION}:{self.chunk_size_chars}:{self.chunk_overlap_chars}"

    @property
    def embedding_identity(self) -> dict[str, str | int]:
        """Everything that changes the stored vectors (ADR 0011, section 4)."""
        if self.embedding_provider == "mock":
            provider, model = "mock", MOCK_EMBEDDING_MODEL
            version = self.embedding_model_version or MOCK_EMBEDDING_VERSION
        elif self.embedding_provider == "fastembed":
            provider = "fastembed"
            model = self.embedding_model or FASTEMBED_DEFAULT_MODEL
            version = self.embedding_model_version or ""
        else:
            # Same label as the LLM provider: the API host, e.g. "localhost".
            provider = urlparse(self.embedding_base_url or "").hostname or "openai_compatible"
            model = self.embedding_model or ""
            version = self.embedding_model_version or ""
        return {
            "provider": provider,
            "model": model,
            "model_version": version,
            "dimension": self.embedding_dimension,
            "chunking_version": self.chunking_version,
        }

    @property
    def embedding_fingerprint(self) -> str:
        """Short ID of the embedding configuration. A new one means re-embedding."""
        canonical = json.dumps(self.embedding_identity, sort_keys=True)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]

    @model_validator(mode="after")
    def _require_llm_settings(self) -> Self:
        keys = {"groq": self.groq_api_key, "gemini": self.google_api_key}
        if self.llm_provider != "mock" and not self.llm_model:
            raise ValueError(f"LLM_MODEL must be set when LLM_PROVIDER={self.llm_provider}.")
        if self.eval_judge_provider != "mock" and not self.eval_judge_model:
            raise ValueError(
                f"EVAL_JUDGE_MODEL must be set when EVAL_JUDGE_PROVIDER={self.eval_judge_provider}."
            )
        if bool(self.llm_fallback_provider) != bool(self.llm_fallback_model):
            raise ValueError("Set both LLM_FALLBACK_PROVIDER and LLM_FALLBACK_MODEL, or neither.")
        for provider in {self.llm_provider, self.llm_fallback_provider, self.eval_judge_provider}:
            if provider in keys and keys[provider] is None:
                name = "GROQ_API_KEY" if provider == "groq" else "GOOGLE_API_KEY"
                raise ValueError(f"{name} must be set to use {provider}.")
        return self

    @model_validator(mode="after")
    def _require_database_url_in_production(self) -> Self:
        if self.app_env == "production" and not self.database_url:
            raise ValueError(
                "DATABASE_URL must be set when APP_ENV=production "
                "(local development defaults are not allowed in production)."
            )
        if self.app_env == "production" and self.auth_enabled and not self.auth_jwt_secret:
            raise ValueError("AUTH_JWT_SECRET must be set when APP_ENV=production.")
        return self

    @property
    def sqlalchemy_database_url(self) -> URL:
        """The URL SQLAlchemy connects to, always using the psycopg (v3) driver."""
        if self.database_url:
            url = make_url(self.database_url.get_secret_value())
            # Accept plain "postgresql://..." (common in hosting dashboards)
            # and switch it to our driver.
            if url.drivername in ("postgresql", "postgres"):
                url = url.set(drivername="postgresql+psycopg")
            return url
        # URL.create escapes special characters in the password for us.
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


@lru_cache
def get_settings() -> Settings:
    """Return the settings, created once and reused (cached)."""
    return Settings()
