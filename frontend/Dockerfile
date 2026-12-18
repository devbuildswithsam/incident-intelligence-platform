# Incident Intelligence frontend image (multi-stage).
# Build context: frontend/   (docker compose builds it for you)

# --- Stage 1: build the static site with Node ------------------------------
FROM node:22-alpine AS build
WORKDIR /app

# Dependencies first (cached until package.json / package-lock.json change).
COPY package.json package-lock.json ./
RUN npm ci

COPY . .
RUN npm run build   # type check + bundle into /app/dist

# --- Stage 2: serve it with nginx --------------------------------------------
# Only the built files are copied over. Node, node_modules and the source code
# stay in stage 1, so the final image is small.
FROM nginx:stable-alpine

# Alpine security updates (IIAPP-1): fixed packages (busybox, ...) can be newer
# than the official image; the CI image scan (trivy) fails on fixable HIGH issues.
RUN apk upgrade --no-cache

# Files in /etc/nginx/templates/ get ${VARIABLES} filled from the environment
# when the container starts, then land in /etc/nginx/conf.d/.
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html

# Where nginx forwards /api requests. docker-compose.yml can override it.
ENV BACKEND_URL=http://backend:8000

EXPOSE 80
