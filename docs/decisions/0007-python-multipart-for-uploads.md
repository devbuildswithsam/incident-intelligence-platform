# 0007. python-multipart for file uploads

- **Status:** Accepted
- **Date:** 2026-12-03
- **Jira:** OPS-18

## Context

OPS-18 adds log file uploads (`POST /api/incidents/{id}/logs`). Browsers, HTML
forms, `curl -F` and the API docs page all send files as
`multipart/form-data`: the file plus its name, wrapped in a "form". FastAPI
and Starlette can only read that format with the `python-multipart` package
installed. Without it, form and file parameters fail at startup.

## Decision

Add **`python-multipart`** as a backend dependency. It's small, pure Python,
has no further dependencies, and is the package FastAPI's documentation uses
for uploads.

How we use it:

- The upload route reads the form itself (`await request.form(max_files=1,
  max_fields=1)`) instead of taking an `UploadFile` parameter. FastAPI would
  read the whole body *before* our code runs. This way we first check the
  `Content-Length` header and refuse an oversized request (413) without
  receiving it.
- The file is then copied in 64 KB chunks while it's checked (size, NUL
  bytes, valid UTF-8) and hashed (SHA-256), so a large file is never held in
  memory all at once.
- The route documents the form with `openapi_extra`, so `/docs` still shows a
  file picker.

## Alternatives considered

- **Raw request body** (`Content-Type: text/plain`, the file name in a header
  or query parameter): no new package, but HTML forms and the upload screen
  we'll build later can't send files this way, and `/docs` couldn't either.
- **Parse multipart by hand:** error-prone, and a classic source of security
  bugs. Not worth it to save one small, well-maintained package.

## Consequences

- One more backend dependency (in `pyproject.toml` / `uv.lock`).
- A request without a `Content-Length` header (chunked upload) is still
  stopped at the size limit, but only after Starlette has received it into a
  temporary file. In Docker, nginx also caps requests at 21 MB
  (`client_max_body_size` in `frontend/nginx.conf.template`). If you raise
  `LOG_UPLOAD_MAX_BYTES`, raise that value too.
