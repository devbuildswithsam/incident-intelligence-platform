# Evaluation set

Synthetic incidents with known (planted) root causes, used to measure the AI
investigation. Everything here is fictional.

- `scenarios/<NN-name>/`: `incident.json`, generated `logs/`, a
  hand-written `ground_truth.yaml` and, for some, `documents/` indexed for
  that scenario only.
- `results/<run id>.json` / `.md`: saved evaluation runs
  (`docker compose run --rm evaluation` from the repo root, or
  `uv run python -m app.ai.evaluation.run` in `backend/`).

See [docs/evaluation.md](../docs/evaluation.md) for the format, the scoring
rubric, and how to add a scenario.
