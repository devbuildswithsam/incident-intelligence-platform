#!/bin/sh
# Container start script for the backend.
set -e  # stop at the first failing command

echo "Applying database migrations (alembic upgrade head)..."
alembic upgrade head

echo "Starting Incident Intelligence API on port 8000..."
# exec: uvicorn replaces this shell, so it receives Docker's stop signal
# directly and shuts down cleanly.
exec uvicorn app.main:app --host 0.0.0.0 --port 8000
