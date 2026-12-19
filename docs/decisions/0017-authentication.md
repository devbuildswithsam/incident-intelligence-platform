# 0017. Authentication: our own users, scrypt passwords, database sessions in a cookie

- **Status:** **Partly superseded by [0026](0026-jwt-sign-in-and-permission-matrix.md)** (IIAPP-6: JWT access tokens and rotating refresh tokens replace the database sessions; a permission matrix with a lead role replaces the role rank). Passwords, sign-in limits, the CSRF header and API tokens still follow this ADR. Was: accepted, chosen by Claude under the owner's P8 go-ahead on 2026-12-06.
- **Date:** 2026-12-06
- **Jira:** OPS-85 (epic OPS-50, P8). Roles follow in OPS-86, the UI in OPS-87, API tokens in OPS-88.

## Context

Until v0.4.0 anyone who could reach the ports could do everything, and every
change was audited under one fixed name (`AUDIT_DEFAULT_ACTOR`). P8 must
deliver "multi-user access with roles" (spec module 13: keep secrets on the
backend, restrict access to sensitive information, audit who did what).

Constraints:

- **Self-hosted, zero cost.** It must work on a laptop with `docker compose up`,
  with no external identity provider or paid service.
- **Small footprint.** The technology adoption rule asks for the simplest
  thing that works, and an explanation for anything big.
- **Browser first.** The React app is served from the same origin as the API
  (nginx proxies `/api`), so cookies work without CORS.
- **Secure by default.** A route added later must not be open by accident.

## Decision

1. **Users in our own database** (`users`): email, display name, role,
   active flag, and a password hash.
2. **Passwords: scrypt from Python's standard library** (`hashlib.scrypt`,
   N=2^14, r=8, p=1, 16-byte random salt). Parameters are stored in the hash
   string, so they can be raised later. Unknown emails still cost one hash, so
   the response time doesn't reveal who has an account.
3. **Sessions in the database** (`user_sessions`): sign-in creates a random
   256-bit token. The browser keeps it in an **HttpOnly, SameSite=Strict
   cookie** limited to `/api`; the database keeps only its **SHA-256 hash**.
   Signing out or deactivating a user deletes rows, which ends sessions at once.
4. **One check in front of every route:** `create_app()` adds `authenticate`
   as an app-wide dependency. Only routes marked `@public` are open (health,
   sign-in, sign-out, "who am I", and the Grafana webhook, which has its own
   secret). A test lists every route in the OpenAPI schema and proves the
   rest answer 401.
5. **CSRF guard:** with a cookie session, writes need an `X-Requested-With`
   header. Other sites can't add custom headers to cross-site requests;
   SameSite=Strict is a second layer.
6. **The actor travels in a context variable** (`app/core/request_context.py`):
   the auth check sets it, services read it through `current_actor()`, and
   jobs store `requested_by` so the worker records their events under the
   person who queued them. Services still don't import FastAPI.
7. **Slowing down guessing:** after `AUTH_MAX_FAILED_LOGINS` failures for one
   email or one client address, sign-in answers 429 for
   `AUTH_LOCKOUT_MINUTES`. Kept in memory (one backend process).
8. **The first admin:** `python -m app.scripts.users create … --role admin`
   (the password at a hidden prompt or on stdin, never as an argument), or
   `FIRST_ADMIN_EMAIL` + `FIRST_ADMIN_PASSWORD`, used once at start-up
   when the users table is empty.
9. **`AUTH_ENABLED`, default true from OPS-87.** It was false in OPS-85 and
   OPS-86, while the UI couldn't sign in yet. OPS-87 added the sign-in page
   and switched the default. `false` remains for private demos.

10. **Roles (OPS-86):** viewer < engineer < admin, checked by the same
    dependency. Default rule by HTTP method (reads: viewer, writes: engineer),
    overridden per route with `@role(...)` (user management and index
    rebuilds: admin; knowledge search and questions: viewer). A role change
    applies on the user's next request, because the role is read from the
    database each time, not stored in the session.

11. **Personal API tokens (OPS-88)** for scripts, CI and MCP clients:
    `Authorization: Bearer opk_<43 random characters>`. Stored like sessions,
    as a SHA-256 hash (plus an 8-character prefix to tell them apart). A token
    acts as its owner with the owner's current role; bearer requests skip the
    CSRF check, since a browser never attaches them by itself. Tokens expire
    (90 days by default, up to a year, or never if the owner chooses), can be
    revoked, and are managed only from a browser session, so a leaked token
    can't mint a replacement. Incident Intelligence's MCP server over HTTP requires one
    (ASGI middleware in front of the MCP app); stdio needs none.

## Alternatives considered

- **An identity provider (Keycloak, Authentik, Auth0).** Strong, with SSO and
  MFA, but a whole extra service (Keycloak needs ~1 GB of RAM) or a hosted
  account. Too heavy for a self-hosted demo. Later, OIDC sign-in could be added
  next to local users.
- **JWTs (signed tokens without a sessions table).** No database lookup, but a
  JWT can't be revoked before it expires (sign-out and deactivation wouldn't
  take effect), and it needs a signing key to manage. One indexed lookup per
  request is cheap at our scale.
- **bcrypt / argon2 libraries.** Good choices, but extra dependencies (argon2
  needs a C extension). scrypt is in the standard library and is a memory-hard
  function recommended by OWASP.
- **Auth as ASGI middleware.** Middleware can't use FastAPI's dependencies or
  their test overrides (our tests share one rolled-back database session through
  `get_db`), so an app-wide dependency is simpler to test.
- **Basic auth from nginx.** No users, roles or audit actor; a single shared
  password.

## Consequences

- Every change is audited under the real user's email.
- New routes are protected automatically. Opening one needs `@public` and a
  change to the list in `tests/test_auth.py`.
- Machine clients (scripts, CI, MCP clients) can't use a cookie; they use
  revocable personal API tokens (point 11). Tokens have no scopes yet: a
  token can do what its owner can.
- The failed-login counter is per process and forgotten on restart: good
  enough to slow guessing, not a full intrusion-prevention system.
- Serving over HTTPS? Set `AUTH_COOKIE_SECURE=true` so the cookie is never
  sent over plain HTTP.
- Behind a proxy, the client address comes from `X-Real-IP` only when
  `AUTH_TRUST_X_REAL_IP=true`, and the proxy must overwrite that header (our
  nginx does). Docker Compose sets it.
