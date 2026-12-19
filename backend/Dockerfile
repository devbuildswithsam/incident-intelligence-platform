# Incident Intelligence backend image.
# Build context: backend/   (docker compose builds it for you)

FROM python:3.12-slim

# Debian security updates (IIAPP-1). The official image is rebuilt only every
# few weeks, so fixed OS packages (openssl, libc, ...) can lag behind; the CI
# image scan (trivy) fails on HIGH/CRITICAL issues that already have a fix.
RUN apt-get update \
    && apt-get upgrade --yes --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

# uv, copied from its official image (pinned to the version used in development).
COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /uvx /bin/

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

# 1) Dependencies first. This layer is cached and only rebuilt when
#    pyproject.toml or uv.lock change, not on every code change.
#    EXTRA_GROUPS adds optional dependency groups: the evaluation image (Compose's
#    `evaluation` service) passes "--group eval" for Ragas (IIAPP-9, ADR 0022);
#    the API image stays without them.
ARG EXTRA_GROUPS=""
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev --no-install-project ${EXTRA_GROUPS}

# 2) Then the application code.
COPY alembic.ini docker-entrypoint.sh ./
COPY alembic ./alembic
COPY app ./app
# The mock external servers (OPS-69): the same image runs them in Compose.
COPY mock_servers ./mock_servers

# Run as an unprivileged user, not root.
# /data/uploads belongs to that user, so it can store uploaded log files
# (docker-compose.yml mounts a volume there; a new volume copies this owner).
RUN useradd --create-home --uid 10001 opspilot \
    && chmod +x docker-entrypoint.sh \
    && mkdir -p /data/uploads \
    && chown opspilot:opspilot /data/uploads
USER opspilot

ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000

# Applies database migrations, then starts the API.
ENTRYPOINT ["./docker-entrypoint.sh"]
