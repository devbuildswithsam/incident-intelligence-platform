# Decision notes (ADRs)

An **Architecture Decision Record** (ADR) is a short note explaining *why* we
chose something. Code shows *what* we did. Six months later, an ADR explains
why we did it and what we decided not to do.

We write one whenever we add a new framework, a library with a big footprint,
or a piece of infrastructure (see the technology adoption rule in spec
Section 9).

## Naming

`NNNN-short-title.md`, numbered in order, for example
`0001-use-uv-for-python-dependencies.md`. Numbers are never reused. If a
decision changes, write a new note and mark the old one **Superseded by NNNN**.

## Template

```markdown
# NNNN. Title

- **Status:** Proposed | Accepted | Superseded by NNNN
- **Date:** YYYY-MM-DD
- **Jira:** OPS-<n>

## Context
What problem are we solving? What constraints apply?

## Decision
What did we choose?

## Alternatives considered
The simpler option(s) and why we didn't pick them.

## Consequences
What gets easier, what gets harder, what we must remember.
```
