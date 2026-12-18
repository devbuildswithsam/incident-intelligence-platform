# 0010. PyYAML for the evaluation ground truth

- **Status:** Accepted
- **Date:** 2026-12-04
- **Jira:** OPS-34

## Context

Each evaluation scenario has a hand-written answer key: the planted root
cause, other acceptable wordings, the key log lines, and what a good report
should call missing. The story asks for it as `ground_truth.yaml`. People
write and review these files, and YAML is easier to write by hand than JSON:
comments, no quotes around most text, and no trailing-comma errors.

Python's standard library can't read YAML.

## Decision

Add **`pyyaml`** as an explicit backend dependency and read the files with
`yaml.safe_load` only.

- It was already installed: `uvicorn[standard]` depends on it. Declaring it
  ourselves means we don't rely on another package's choices.
- `safe_load` builds only plain data (dicts, lists, strings, numbers). It
  never creates Python objects from tags, so a scenario file can't run code.
- After loading, Pydantic checks the content (`GroundTruth` in
  `app/ai/evaluation/scenarios.py`). Unknown fields are errors.

## Alternatives considered

- **JSON** (`ground_truth.json`): no new dependency, but no comments, and
  harder to edit by hand. The incident records stay JSON (`incident.json`),
  the same format as `sample_data/`.
- **TOML** (`tomllib` is in the standard library): readable, but awkward for
  lists of objects such as `key_evidence`.

## Consequences

- One more direct dependency in `pyproject.toml` (no change to `uv.lock`
  versions: it was already locked).
- Always use `yaml.safe_load`, never `yaml.load`.
