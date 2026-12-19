"""A repeatable performance benchmark (OPS-92).

    uv run python -m app.scripts.benchmark                  # full size (a few minutes)
    uv run python -m app.scripts.benchmark --scale 0.1      # 10% of the data, quick look
    uv run python -m app.scripts.benchmark --out ../docs/benchmarks/run.md

What it does:

1. Brings the database to the latest migration, and **refuses to run if it
   already holds incidents**: point DATABASE_URL at an empty database made
   for the benchmark (see docs/performance.md). Nothing is cleaned up
   afterwards, so the data can be looked at; drop the database when done.
2. Fills it with a synthetic, fictional load (full size): 5,000 incidents,
   200,000 log lines (20 files of 10,000 lines, uploaded and parsed through
   the API, which is itself measured) and about 500 knowledge chunks (25
   runbooks, uploaded and indexed through the API with the mock embedder).
3. Times the main API paths in this process (the real app, routes, database
   and serialisation; no network), repeating each one, and prints p50, p95
   and the slowest run in milliseconds as a Markdown table.

Settings for the run (whatever .env says): sign-in off, jobs inline, mock
LLM and mock embedder, no external tools or integrations, investigations
don't stop to ask the engineer a question, uploads in a
temporary folder. So the numbers measure Incident Intelligence, not a provider.
"""

import argparse
import io
import math
import platform
import random
import statistics
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import func, insert, select, text

from alembic import command
from app import __version__
from app.core.config import get_settings
from app.db.session import get_engine, get_sessionmaker
from app.main import create_app
from app.models.incident import Incident
from app.models.knowledge import KnowledgeChunk

BACKEND = Path(__file__).resolve().parents[2]
SEED = 92

SERVICES = [
    "checkout-api", "payment-gateway", "order-service", "inventory-sync", "loyalty-consumer",
    "search-api", "pricing-engine", "notification-worker", "report-jobs", "auth-service",
]  # fmt: skip
PROBLEMS = [
    ("timeout talking to {dep}", "Requests to {dep} time out after 30s"),
    ("connection pool exhausted", "No free database connections in the pool"),
    ("high error rate after release", "5xx rate went up after the {ver} deploy"),
    ("queue backlog growing", "Consumer lag on {dep} keeps growing"),
    ("certificate expired", "TLS handshake to {dep} fails: certificate expired"),
    ("disk full on {host}", "No space left on device on {host}"),
    ("out of memory", "Container restarted with OOMKilled"),
    ("slow queries", "p95 latency above 2s on {dep} queries"),
]
WORDS = ["cache", "retry", "latency", "memory", "pool", "socket", "ledger", "batch", "replica"]


# --- Results ----------------------------------------------------------------------------


@dataclass
class Timing:
    name: str
    runs: list[float] = field(default_factory=list)  # milliseconds
    note: str = ""

    def percentile(self, p: float) -> float:
        ordered = sorted(self.runs)
        # Nearest rank: the smallest value with at least p% of the runs at or below it.
        rank = max(1, math.ceil(p / 100 * len(ordered)))
        return ordered[rank - 1]

    def row(self) -> str:
        return (
            f"| {self.name} | {len(self.runs)} | {statistics.median(self.runs):.1f} | "
            f"{self.percentile(95):.1f} | {max(self.runs):.1f} | {self.note} |"
        )


def timed(name: str, runs: int, call: Callable[[int], object], note: str = "") -> Timing:
    """Call `call(i)` `runs` times (after one warm-up call) and time each call."""
    call(-1)
    timing = Timing(name, note=note)
    for i in range(runs):
        started = time.perf_counter()
        call(i)
        timing.runs.append((time.perf_counter() - started) * 1000)
    return timing


def check(response, expected: int = 200):
    if response.status_code != expected:
        raise SystemExit(
            f"{response.request.method} {response.request.url.path} answered "
            f"{response.status_code}: {response.text[:300]}"
        )
    return response


# --- Synthetic data -----------------------------------------------------------------------


def incident_rows(count: int, rng: random.Random) -> list[dict]:
    now = datetime(2026, 12, 1, tzinfo=UTC)
    rows = []
    for _ in range(count):
        service = rng.choice(SERVICES)
        title, description = rng.choice(PROBLEMS)
        values = {
            "dep": rng.choice(SERVICES),
            "ver": f"{rng.randint(1, 9)}.{rng.randint(0, 20)}.{rng.randint(0, 9)}",
            "host": f"{service}-{rng.randint(1, 12):02d}",
        }
        started = now - timedelta(days=rng.uniform(0, 3 * 365))
        resolved = rng.random() < 0.85
        rows.append(
            {
                "title": f"{service}: {title.format(**values)}",
                "description": (
                    f"{description.format(**values)}. Seen by the {rng.choice(WORDS)} checks. "
                    "Synthetic benchmark incident (fictional)."
                ),
                "priority": rng.choice(["P1", "P2", "P2", "P3", "P3", "P3", "P4"]),
                "status": "Closed" if resolved else rng.choice(["New", "In Progress", "On Hold"]),
                "category": rng.choice(["application", "infrastructure", "database", "network"]),
                "environment": "production" if rng.random() < 0.8 else "staging",
                "affected_system": service,
                "started_at": started,
                "detected_at": started + timedelta(minutes=rng.randint(1, 30)),
                "resolved_at": started + timedelta(hours=rng.uniform(1, 12)) if resolved else None,
                "created_at": started + timedelta(minutes=rng.randint(1, 30)),
            }
        )
    return rows


def log_file(lines: int, seed: int, service: str) -> bytes:
    """A log in the sample logs' format: mostly INFO, a WARN/ERROR mix, one error spike,
    a config change and a deploy. All values are made up."""
    rng = random.Random(seed)
    start = datetime(2026, 11, 3, 1, 0, tzinfo=UTC)
    spike_from, spike_to = int(lines * 0.6), int(lines * 0.7)
    out = io.StringIO()
    for n in range(lines):
        moment = start + timedelta(milliseconds=n * 350 + rng.randint(0, 300))
        stamp = moment.strftime("%Y-%m-%d %H:%M:%S,") + f"{moment.microsecond // 1000:03d}"
        thread = f"{service}-worker-{rng.randint(1, 16)}"
        trace = f"[trace={rng.getrandbits(64):016x}]"
        if n == spike_from - 50:
            level, logger, message = (
                "INFO",
                "c.a.config.Reloader",
                ("Config reloaded: db.pool.max_size changed from 50 to 10"),
            )
        elif n == spike_from - 200:
            level, logger, message = (
                "INFO",
                "c.a.deploy.Agent",
                (f"Deployment started: {service} version 4.{seed % 9}.{n % 7}"),
            )
        elif spike_from <= n < spike_to and rng.random() < 0.5:
            level, logger, message = (
                "ERROR",
                "c.a.db.Pool",
                (
                    f"Timeout waiting for a connection after 30000ms (pool size 10, "
                    f"waiting {rng.randint(20, 400)})"
                ),
            )
        else:
            roll = rng.random()
            if roll < 0.02:
                level, logger, message = (
                    "ERROR",
                    "c.a.http.Client",
                    (
                        f"Call to {rng.choice(SERVICES)} failed: HTTP 503 after "
                        f"{rng.randint(1, 3)} retries order=ORD-{rng.randint(10**7, 10**8 - 1)}"
                    ),
                )
            elif roll < 0.07:
                level, logger, message = (
                    "WARN",
                    "c.a.cache.Client",
                    (
                        f"Slow cache read key=session:{rng.getrandbits(32):08x} "
                        f"took {rng.randint(200, 900)}ms"
                    ),
                )
            else:
                level, logger, message = (
                    "INFO",
                    "c.a.orders.Handler",
                    (f"Processed request {rng.choice(WORDS)} duration_ms={rng.randint(5, 120)}"),
                )
        out.write(f"{stamp} {level:<5} [{thread}] {logger} {trace} - {message}\n")
    return out.getvalue().encode()


def runbook(number: int, sections: int) -> bytes:
    rng = random.Random(SEED * 1000 + number)
    service = SERVICES[number % len(SERVICES)]
    parts = [f"# Runbook {number}: {service} (fictional)\n"]
    for s in range(sections):
        topic = rng.choice(PROBLEMS)[0].format(dep=rng.choice(SERVICES), ver="2.0.0", host="h1")
        steps = "\n".join(
            f"{k + 1}. Check the {rng.choice(WORDS)} dashboard for {service}, then "
            f"{rng.choice(['restart', 'scale', 'drain', 'roll back', 'page'])} the "
            f"{rng.choice(WORDS)} {rng.choice(['service', 'consumer', 'replica', 'pool'])}. "
            f"Wait {rng.randint(1, 10)} minutes and confirm the {rng.choice(WORDS)} "
            "metric is back to normal before you close the incident."
            for k in range(6)
        )
        parts.append(f"\n## {s + 1}. When {service} reports {topic}\n\n{steps}\n")
    return "".join(parts).encode()


# --- The run -------------------------------------------------------------------------------


def prepare_settings(upload_dir: Path) -> None:
    settings = get_settings()
    overrides = {
        "auth_enabled": False,
        "job_execution": "inline",
        "llm_provider": "mock",
        "embedding_provider": "mock",
        "investigation_external_tools": False,
        "investigation_ask_engineer": False,  # no pause for a human answer
        "jira_adapter": "off",
        "grafana_adapter": "off",
        "crm_adapter": "off",
        "upload_dir": upload_dir,
        "langsmith_tracing": False,
        "log_level": "WARNING",
    }
    for name, value in overrides.items():
        setattr(settings, name, value)


def ensure_empty_database(alembic_ini: Path) -> str:
    engine = get_engine()
    command.upgrade(Config(str(alembic_ini)), "head")
    with engine.connect() as connection:
        incidents = connection.scalar(select(func.count()).select_from(Incident))
    if incidents:
        raise SystemExit(
            f"The database {engine.url.database!r} already has {incidents} incidents. "
            "The benchmark needs an empty database of its own: see docs/performance.md."
        )
    return engine.url.render_as_string(hide_password=True)


def load(client: TestClient, scale: float, log: Callable[[str], None]) -> dict:
    rng = random.Random(SEED)
    n_incidents = max(50, round(5000 * scale))
    n_files = max(2, round(20 * scale))
    lines_per_file = 10_000
    n_runbooks = max(2, round(25 * scale))

    started = time.perf_counter()
    with get_sessionmaker()() as session:
        session.execute(insert(Incident), incident_rows(n_incidents, rng))
        session.commit()
        ids = list(session.scalars(select(Incident.id).order_by(Incident.id)))
    log(f"  {n_incidents} incidents in {time.perf_counter() - started:.1f}s")

    uploads = Timing("Upload and parse a 10,000-line log (POST .../logs)")
    files: list[tuple[int, int]] = []  # (incident id, log file id)
    for f in range(n_files):
        incident_id = ids[-(f + 1)]  # the newest incidents get the logs
        service = SERVICES[f % len(SERVICES)]
        content = log_file(lines_per_file, SEED + f, service)
        began = time.perf_counter()
        response = check(
            client.post(
                f"/api/incidents/{incident_id}/logs",
                files={"file": (f"{service}.log", content, "text/plain")},
            ),
            201,
        )
        uploads.runs.append((time.perf_counter() - began) * 1000)
        log_file_id = response.json()["id"]
        [stored] = check(client.get(f"/api/incidents/{incident_id}/logs")).json()
        if stored["status"] != "parsed":
            raise SystemExit(f"Log upload not parsed: {stored}")
        files.append((incident_id, log_file_id))
    lines_per_second = lines_per_file / (statistics.median(uploads.runs) / 1000)
    uploads.note = f"{lines_per_second:,.0f} lines/s (median)"
    log(f"  {n_files} log files x {lines_per_file:,} lines, {uploads.note}")

    began = time.perf_counter()
    for r in range(n_runbooks):
        check(
            client.post(
                "/api/documents",
                files={"file": (f"runbook-{r:02d}.md", runbook(r, 18), "text/markdown")},
            ),
            201,
        )
    with get_sessionmaker()() as session:
        chunks = session.scalar(select(func.count()).select_from(KnowledgeChunk))
    log(f"  {n_runbooks} runbooks, {chunks} knowledge chunks in {time.perf_counter() - began:.1f}s")
    return {
        "incident_ids": ids,
        "files": files,
        "uploads": uploads,
        "counts": {
            "incidents": n_incidents,
            "log_lines": n_files * lines_per_file,
            "log_files": n_files,
            "knowledge_chunks": chunks,
        },
    }


def measure(client: TestClient, data: dict, runs: int) -> list[Timing]:
    ids: list[int] = data["incident_ids"]
    files: list[tuple[int, int]] = data["files"]
    big_incident, big_file = files[0]
    pick = random.Random(SEED + 1)

    def get(path: str, **params):
        return lambda _i: check(client.get(path, params=params))

    terms = ["timeout", "pool", "certificate", "INC-1", "nothing-matches-this"]
    timings = [
        timed("List incidents, page 1 (newest first)", runs, get("/api/incidents")),
        timed(
            "List incidents, page 100",
            runs,
            get("/api/incidents", page=100, page_size=20),
        ),
        timed(
            "Search incidents by text",
            runs,
            lambda i: check(client.get("/api/incidents", params={"q": terms[i % len(terms)]})),
        ),
        timed(
            "Filter incidents (status + priority, by priority)",
            runs,
            get("/api/incidents", status=["New", "In Progress"], priority="P1", sort="-priority"),
        ),
        timed(
            "Open one incident",
            runs,
            lambda _i: check(client.get(f"/api/incidents/{pick.choice(ids)}")),
        ),
        timed("Log files of an incident", runs, get(f"/api/incidents/{big_incident}/logs")),
        timed(
            "Log entries: first page of 100",
            runs,
            get(f"/api/incidents/{big_incident}/logs/{big_file}/entries"),
        ),
        timed(
            "Log entries: ERROR + keyword filter",
            runs,
            get(
                f"/api/incidents/{big_incident}/logs/{big_file}/entries", level="ERROR", q="timeout"
            ),
        ),
        timed(
            "Log entries: deep page (offset 9,000)",
            runs,
            get(f"/api/incidents/{big_incident}/logs/{big_file}/entries", offset=9000),
        ),
        timed("Log facets", runs, get(f"/api/incidents/{big_incident}/logs/facets")),
        timed("Error groups", runs, get(f"/api/incidents/{big_incident}/error-groups")),
        timed("Timeline", runs, get(f"/api/incidents/{big_incident}/timeline")),
        timed(
            "Evidence summary (the pack for the LLM)",
            runs,
            get(f"/api/incidents/{big_incident}/evidence-summary"),
        ),
        timed(
            "Evidence page: one log line by ID",
            runs,
            lambda i: check(client.get(f"/api/evidence/EV-LOG-{big_file}:{1 + (i * 397) % 9000}")),
        ),
        timed(
            "Knowledge search",
            runs,
            lambda i: check(
                client.post(
                    "/api/knowledge/search",
                    json={"query": f"what to do when the pool times out ({terms[i % 3]})"},
                )
            ),
        ),
    ]
    investigation_runs = max(3, runs // 4)

    def investigate(i: int):
        incident_id, _file = files[(i + 1) % len(files)]
        started = check(client.post(f"/api/incidents/{incident_id}/investigations"), 202)
        done = check(client.get(f"/api/investigations/{started.json()['id']}")).json()
        if done["status"] != "succeeded":
            raise SystemExit(f"Investigation did not succeed inline: {done['status']}")

    timings.append(
        timed(
            "Investigation with the mock LLM (inline, end to end)", investigation_runs, investigate
        )
    )
    timings.insert(5, data["uploads"])
    return timings


def report(timings: Sequence[Timing], counts: dict, database: str, total_seconds: float) -> str:
    settings = get_settings()
    machine = (
        f"{platform.system()} {platform.release()}, {platform.machine()}, "
        f"{platform.processor() or 'CPU unknown'}, Python {platform.python_version()}"
    )
    lines = [
        f"# Incident Intelligence benchmark ({datetime.now(UTC):%Y-%m-%d %H:%M} UTC)",
        "",
        f"- Version: {__version__}",
        f"- Machine: {machine}",
        f"- Database: {database}",
        (
            f"- Data: {counts['incidents']:,} incidents, {counts['log_lines']:,} log lines in "
            f"{counts['log_files']} files, {counts['knowledge_chunks']:,} knowledge chunks"
        ),
        (
            f"- Settings: jobs inline, mock LLM and embedder (dimension "
            f"{settings.embedding_dimension}), sign-in off, no external tools, "
            "no question to the engineer"
        ),
        f"- Whole run: {total_seconds:.0f}s",
        "",
        "Times in milliseconds, measured in-process (no network).",
        "",
        "| Path | Runs | p50 | p95 | Max | Note |",
        "|---|---:|---:|---:|---:|---|",
        *[timing.row() for timing in timings],
        "",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.scripts.benchmark",
        description="Fill an empty database with synthetic data and time the main API paths.",
    )
    parser.add_argument("--scale", type=float, default=1.0, help="data size (1 = full size)")
    parser.add_argument("--runs", type=int, default=20, help="timed runs per path (default 20)")
    parser.add_argument("--out", type=Path, help="also write the Markdown report to this file")
    args = parser.parse_args(argv)
    if not 0 < args.scale <= 2 or not 1 <= args.runs <= 1000:
        parser.error("--scale must be in (0, 2] and --runs in [1, 1000]")

    began = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="incident-intel-bench-") as upload_dir:
        prepare_settings(Path(upload_dir))
        database = ensure_empty_database(BACKEND / "alembic.ini")
        print(f"Benchmark database: {database}", file=sys.stderr)
        with TestClient(create_app()) as client:
            print("Loading synthetic data...", file=sys.stderr)
            data = load(client, args.scale, lambda line: print(line, file=sys.stderr))
            with get_engine().connect() as connection:
                # Fresh statistics, as autovacuum would have after a while in real use.
                connection.execute(text("ANALYZE"))
                connection.commit()
            print("Measuring...", file=sys.stderr)
            timings = measure(client, data, args.runs)
    markdown = report(timings, data["counts"], database, time.perf_counter() - began)
    print(markdown)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(markdown, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
