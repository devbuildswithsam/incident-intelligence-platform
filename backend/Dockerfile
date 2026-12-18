# OpsPilot AI backend image.
# Build context: backend/   (docker compose builds it for you)

FROM python:3.12-slim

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
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev --no-install-project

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
