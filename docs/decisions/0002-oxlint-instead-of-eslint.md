# 0002. oxlint instead of ESLint for the frontend

- **Status:** Accepted
- **Date:** 2026-12-03
- **Jira:** OPS-6

## Context

The planned stack named ESLint for frontend linting. When we created the
frontend with the official Vite `react-ts` template, it came with
**TypeScript 7** and **oxlint** instead of ESLint.

We tried adding ESLint anyway. npm refused: `typescript-eslint` (the plugin
ESLint needs to understand TypeScript) only supports TypeScript up to 6.0.

## Decision

Keep the template's defaults: **oxlint** with TypeScript 7. Run it as
`npm run lint` (`oxlint --deny-warnings`, so warnings fail CI). Prettier,
Vitest and React Testing Library stay as planned.

## Alternatives considered

- **ESLint + TypeScript 6.0:** stays on the original plan, but pins an older
  TypeScript than the template ships and adds several packages and a larger
  config.
- **ESLint with `--legacy-peer-deps` on TypeScript 7:** forces an unsupported
  combination. Lint could break or report wrong results.

## Consequences

- One small dev dependency and a tiny config (`.oxlintrc.json`). Much faster
  lint runs.
- oxlint implements most popular ESLint rules, including React hooks rules.
  Its `set-state-in-effect` rule already caught a real issue in OPS-6.
- Some niche ESLint plugins have no oxlint version. If we need one later, we
  can revisit this once `typescript-eslint` supports TypeScript 7.
- CLAUDE.md's tech stack now says oxlint.
