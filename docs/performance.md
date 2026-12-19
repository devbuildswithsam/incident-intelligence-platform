# Performance (OPS-92)

Incident Intelligence's demo data is tiny: a few incidents, a few hundred log lines. Real
support teams upload large logs and keep years of incidents. This page shows
how to measure Incident Intelligence with a realistic amount of data, what we measured,
and what we changed because of it.

## Run the benchmark

The benchmark needs an **empty database of its own**. It refuses to run
against a database that already has incidents, so it can't mix synthetic
data into yours. With the Docker Compose database running
(`docker compose up -d db`):

```powershell
# 1. An empty database for the benchmark
docker compose exec db psql -U incident_intel -d postgres -c "CREATE DATABASE incident_intel_bench"

# 2. Run it (from backend/). It applies the migrations itself.
cd backend
$env:POSTGRES_DB = "incident_intel_bench"
uv run python -m app.scripts.benchmark                     # full size, about 1-2 minutes
uv run python -m app.scripts.benchmark --scale 0.1         # 10% of the data, quick look
uv run python -m app.scripts.benchmark --out ..\bench.md   # also save the report
Remove-Item Env:POSTGRES_DB

# 3. Drop the database when you're done
docker compose exec db psql -U incident_intel -d postgres -c "DROP DATABASE incident_intel_bench WITH (FORCE)"
```

(Git Bash: `POSTGRES_DB=incident_intel_bench uv run python -m app.scripts.benchmark`.)
If you set `DATABASE_URL` in `.env`, point it at the benchmark database
instead. The script prints the database it uses (password hidden) before it
writes anything.

Options: `--scale` (data size, 1 = full), `--runs` (timed runs per path,
default 20), `--out` (write the Markdown report to a file).

### What it does

1. **Loads synthetic, fictional data** (full size):
   - **5,000 incidents** spread over three years, with mixed priorities, statuses, categories and environments. They are inserted directly, in one statement.
   - **200,000 log lines**: 20 files of 10,000 lines, **uploaded and parsed through the API**, so this step is itself measured. Each file has a normal background of INFO lines, a few WARN and ERROR lines, a deploy, a config change and an error spike, like a real incident.
   - **About 500 knowledge chunks**: 25 runbooks uploaded through the API, then chunked and embedded with the mock embedder.
2. **Runs `ANALYZE`**, so PostgreSQL has fresh statistics, as it would after a while in real use.
3. **Times each path**: one warm-up call, then 20 timed calls (5 for investigations). It reports **p50** (the median), **p95** (nearest rank: 19 of 20 calls were at least this fast) and the slowest call.

Settings for the run, whatever `.env` says:
- sign-in off;
- jobs run inline;
- mock LLM and mock embedder;
- no external MCP tools or integrations;
- investigations don't stop to ask the engineer a question;
- uploads go to a temporary folder.

So the numbers measure Incident Intelligence itself, not a model provider.

The calls run **in-process** (the real app, routes, database and
serialisation, but no network and no nginx). A browser adds a few
milliseconds of network on top.

## Results

**Machine:**
- Windows 11 laptop, Intel Core i5-8250U (4 cores, 8 threads, 1.6 GHz), 12 GB RAM.
- Python 3.12.10.
- PostgreSQL 16.16 (`pgvector/pgvector` image) in Docker Desktop on the same machine.

**Data:** 5,000 incidents; 200,000 log lines in 20 files; 470 knowledge chunks.

All times are in milliseconds. "Before" is v0.4.0 with OPS-91; "After" is with the OPS-92 fixes. Both runs used the same script and data.

| Path | Before p50 | Before p95 | After p50 | After p95 |
|---|---:|---:|---:|---:|
| List incidents, page 1 (newest first) | 16.7 | 19.5 | 16.9 | 18.7 |
| List incidents, page 100 | 18.1 | 22.4 | 18.0 | 22.7 |
| Search incidents by text | 44.2 | 52.1 | 46.4 | 60.2 |
| Filter incidents (status + priority, by priority) | 14.3 | 18.4 | 13.8 | 24.5 |
| Open one incident | 10.1 | 13.4 | 15.6 | 20.2 |
| **Upload and parse a 10,000-line log** | **2,524.5** | **2,760.5** | **961.9** | **1,077.0** |
| Log files of an incident | 11.8 | 13.6 | 13.0 | 13.8 |
| Log entries: first page of 100 | 21.5 | 28.1 | 21.4 | 32.3 |
| Log entries: ERROR + keyword filter | 29.0 | 41.1 | 26.4 | 30.3 |
| Log entries: deep page (offset 9,000) | 21.6 | 26.0 | 21.5 | 25.5 |
| Log facets | 23.9 | 24.8 | 29.3 | 35.7 |
| Error groups | 17.0 | 20.8 | 18.2 | 19.6 |
| **Timeline** | **427.7** | **472.2** | **103.9** | **114.2** |
| **Evidence summary** (the pack for the LLM) | **428.4** | **530.8** | **116.9** | **171.0** |
| Evidence page: one log line by ID | 12.8 | 14.5 | 13.1 | 14.0 |
| Knowledge search | 28.7 | 31.2 | 28.3 | 31.0 |
| **Investigation with the mock LLM** (end to end) | **987.5** | 996.2 | **690.5** | 979.7 |

Notes on the results:
- **Log parsing throughput** went from **3,961 to 10,396 lines per second**: a 10,000-line file is ready in about 1 second instead of 2.5.
- **Investigation p95** is the slowest of only 5 runs, so compare the p50.
- **Differences of a few milliseconds** on the fast paths are noise: the laptop was doing other work too.

## What we changed, and why

1. **Log entries are stored with PostgreSQL `COPY`.**
   - The old code passed 1,000 rows at a time to `session.execute(insert(LogEntry), rows)`. That looks like one statement, but the driver sends one `INSERT` per row: 10,000 round trips for a 10,000-line file.
   - We also tried one big `INSERT … VALUES (…), (…), …`, which was even slower, because SQLAlchemy spends seconds building a statement with 150,000 parameters.
   - `COPY … FROM STDIN` is PostgreSQL's bulk-loading command. It streams all the rows in one command, on the session's own connection, so it is still part of the same transaction.
   - The insert step went from about 2 s to 0.4 s.
   - (`LogEntryRepository.add_many`)
2. **Fewer checks per value while preparing rows.** `_storable`, which removes NUL characters and replaces NaN before storing, runs for every value of every entry. It now returns plain strings, numbers and `None` at once, and only does the full checks for other types. (`log_parsing_service.py`)
3. **Change detection uses one `lower()` and plain `LIKE`s.**
   - The timeline and the evidence summary look for deploys, config changes, restarts and similar events. They search the incident's log messages for about 50 keywords.
   - The old query used one `ILIKE` per keyword. `ILIKE` folds the case of the whole message again for every keyword: 50 times per row.
   - Now the message is lowercased once and compared with `LIKE ANY (ARRAY[…])`.
   - Same results (a test checks that the case doesn't matter and that `%` and `_` in a keyword aren't wildcards). The query went from about 370 ms to 60 ms per call.
   - (`LogEntryRepository.change_candidates`)
   - We also tried one regular expression with all the keywords (`~*`). It was slower: 480 ms.

### What we checked and left alone

- **Indexes.**
  - Incident lists and filters use the indexes on `status`, `priority` and `created_at`.
  - Log entries use the `(log_file_id, line_no)` unique index, so even page 90 of a file costs about 22 ms.
  - We found no missing index that made a measured path slow.
- **N+1 queries.** Opening an incident, its log files, error groups and evidence pages all take one or a few queries (10–20 ms in total, most of it the request itself).
- **Unbounded queries.**
  - The lists that grow with data are limited or paged: incidents, log entries, error groups, investigations, jobs and searches.
  - A few per-incident lists return everything: the audit history, timeline markers, pending actions and root causes. They grow only with what people do on one incident (tens of rows), so we left them. If one ever gets long, it should get paging like the incident list.
- **Incident text search** (`?q=`) is an `ILIKE` over the title, description and code of every incident: about 45 ms for 5,000 incidents. It grows linearly. At around 50,000 incidents a trigram index (`pg_trgm`, which ships with PostgreSQL) would be the next step; that is a follow-up, not needed yet.

## Updating this page

Run the benchmark on `main` before and after a change that could affect speed,
on the same machine, and replace the tables. CI runs the benchmark at 2% size
on every pull request, only to check that it still works: the numbers from a
shared CI machine aren't comparable.
