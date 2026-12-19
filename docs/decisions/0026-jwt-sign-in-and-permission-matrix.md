# 0026. JWT sign-in with refresh rotation, and a permission matrix

- **Status:** Accepted (IIAPP-6, under the owner's batch approval of the brief, section 7.3).
- **Date:** 2026-12-19
- **Supersedes:** the session and role parts of [0017](0017-authentication.md)
  (point 3, database sessions, and the viewer/engineer/admin rank). Its
  passwords, sign-in limits, CSRF header and API tokens still apply.

## Problem

v1 had three roles ranked viewer < engineer < admin, and one rule: reads need
a viewer, writes an engineer. That was simple but too coarse for an AI
copilot that can write to other systems:

- The person who drafted a Jira defect could also approve and send it. The
  "four-eyes" rule was an opt-in setting (`REQUIRE_SECOND_APPROVER`).
- An engineer could confirm the AI's root cause on their own.
- API tokens did whatever their owner could, so a token pasted into an MCP
  client could also delete documents.
- The check lived only on routes. A worker job, a script or the MCP server
  calling a service went around it.

The brief (7.3) asks for JWT access tokens, rotating refresh tokens, a lead
role, a permission matrix with deny by default, checks in two places, a
route-coverage test, separation of duties, scoped API tokens and agents that
act on behalf of the user.

## Simpler alternative

Keep v1's database sessions and add a `lead` rank. That needs no new code
path, and a session is revocable at once. It doesn't give scoped tokens, a
service-layer check, or the short-lived, signed access token the brief asks
for. A rank also can't say "a lead approves, but an admin manages users and a
lead doesn't". So we went with permissions.

## Decision

1. **Permissions, not ranks** (`app/core/permissions.py`). Fifteen permissions
   (`incident:read`, `action:approve`, `user:manage`, …). Each role grants a
   set; each role's set contains the one below. The matrix is in code (and
   mirrored in `frontend/src/types/auth.ts` only to hide buttons).
2. **Deny by default.** Every route declares `@requires(Permission.X)` or
   `@public`. A route with neither is refused for everyone, and
   `tests/test_roles.py::test_every_route_declares_a_permission` fails, so
   it never ships.
3. **Two places.** The app-wide dependency (`app/api/security.py`) checks the
   route's permission. Sensitive services check again with
   `authorize()` (`app/services/authorization.py`), using the acting
   `Principal` (a context variable). This catches callers that aren't routes:
   worker jobs (they act as the user who queued them, with that user's
   *current* role), the MCP server and scripts. No principal (sign-in off, an
   operator's script) means trusted, as before.
4. **Separation of duties, always on.** Approving and rejecting an action
   needs `action:approve` (a lead). Whoever drafted an action can't approve
   it, even an admin. The setting `REQUIRE_SECOND_APPROVER` is removed.
5. **Object-level checks.** Editing someone else's draft, or answering
   someone else's investigation, needs a lead.
6. **JWT access tokens** (PyJWT, HS256, 15 minutes, `AUTH_ACCESS_MINUTES`).
   They're signed with `AUTH_JWT_SECRET` (required in production; a random
   per-process key in development). Only HS256 is accepted, and the claims
   `sub`, `fam`, `typ`, `iss`, `iat` and `exp` are required. They're sent as an
   HttpOnly cookie for the browser, or `Authorization: Bearer` for anything
   else.
7. **Refresh tokens rotate.** A random token (only its SHA-256 hash is
   stored in `refresh_tokens`) lives `AUTH_SESSION_HOURS`. It is in an
   HttpOnly cookie limited to `/api/auth`. Each use marks it used and issues a
   new one in the same *family*. Using a token a second time means it was
   copied, so the whole family is revoked and the event is audited.
8. **Revocation is immediate.** Each request also checks that the user is
   active and that the token's family isn't revoked, and it reads the role
   from the database. Signing out, a password change, deactivation and a role
   change all take effect on the next request, not after 15 minutes. That
   costs one indexed query per request, which is cheap for this app.
9. **Scoped API tokens.** A token's permissions are its owner's role *and*
   its scopes (default: `incident:read`, `knowledge:read`). Scopes beyond
   the role are refused at creation. The MCP server maps each tool to a
   permission, so a token decides which tools an MCP client can call.
10. **Audit.** Sign-in success and failure, refresh, refresh-token reuse,
    sign-out, token creation and revocation, every permission denial
    (`permission.denied`, with the permission and the route), role changes
    and approvals.

PyJWT was already installed as a dependency of the MCP SDK. It is now
declared directly. It is the most used JWT library for Python, and HS256
needs no `cryptography` extras.

## Consequences

- Existing users keep their roles. `lead` is new, so promote whoever should
  approve actions and confirm root causes.
- Existing API tokens get every scope in the migration, so they keep working.
  New tokens are read-only unless the owner picks more.
- The browser renews its access token on a 401 (one shared refresh at a
  time), so users still stay signed in for `AUTH_SESSION_HOURS`.
- A stolen access token works until it expires *or* its sign-in ends,
  whichever comes first.
