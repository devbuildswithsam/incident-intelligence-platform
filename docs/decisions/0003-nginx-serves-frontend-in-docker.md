# 0003. nginx serves the frontend in Docker

- **Status:** Accepted
- **Date:** 2026-12-03
- **Jira:** OPS-7

## Context

`docker compose up` must give a working app with nothing but Docker
installed. The frontend is a React single-page app. `npm run build` turns it
into static files (HTML, JS, CSS) that need a web server. The browser also
needs to reach the backend's `/api`, ideally on the same origin so there's no
CORS setup.

## Decision

The frontend image is a **multi-stage build**:

1. `node:22-alpine` runs `npm ci` and `npm run build`.
2. `nginx:stable-alpine` serves `dist/` and proxies `/api/` to the backend.

The backend address comes from the `BACKEND_URL` environment variable through
nginx's built-in template mechanism (`/etc/nginx/templates`), so it isn't
hard-coded.

## Alternatives considered

- **Run the Vite dev server in the container:** no new tool, but the dev
  server is for development only. It's slower, unoptimised, and needs all of
  Node and the dependencies at runtime (an image of several hundred MB).
- **Let FastAPI serve the static files:** one container fewer, but it mixes
  frontend hosting into the API, and the API would also serve the page.
- **Caddy / other servers:** fine choices, but nginx is the most common, is
  well documented, and is tiny in its Alpine variant.

## Consequences

- Small final image (nginx plus static files only), and fast startup.
- The same-origin `/api` proxy works exactly like the Vite dev proxy, so the
  frontend code is identical in development and in Docker.
- Long-term caching of hashed assets, and SPA fallback to `index.html` for
  client-side routes.
- nginx runs its master process as root inside the container (the default). If
  hardening is needed (P8), switch to `nginxinc/nginx-unprivileged`.
