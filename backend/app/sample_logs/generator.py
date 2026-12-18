"""The engine of the synthetic log generator.

Builds realistic but completely fake log files for the sample incidents:
background "noise" (normal traffic) plus the failure each scenario plants
(see scenarios.py).

Two promises:

- **Deterministic.** Every random choice comes from `random.Random` seeded
  with the seed, the incident and the file name, and every time is derived
  from the incident's times, never from "now". Same seed, same bytes.
- **Fictional.** Names, emails (@example.com, .example), phone numbers
  (+1-555-01xx, reserved for fiction), card numbers (public test numbers),
  IP addresses (documentation ranges) and tokens are made up. They look real
  enough to test PII redaction (P2), and that's the point.
"""

from __future__ import annotations

import base64
import json
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from app.sample_logs.scenarios import Scenario
    from app.schemas.sample_data import SampleIncident

DEFAULT_SEED = 42
# With stop_after_detection: logs end this long after the incident was detected.
COLLECTED_AFTER = timedelta(minutes=30)

LogFormat = Literal["jsonl", "text", "syslog"]
Level = Literal["DEBUG", "INFO", "WARN", "ERROR", "FATAL"]
NoiseProfile = Literal["web", "worker", "infra", "database"]


# --- Fake data ---------------------------------------------------------------

FIRST_NAMES = (
    "priya", "arjun", "neha", "rahul", "ananya", "vikram", "meera", "kabir",
    "sara", "daniel", "fatima", "li", "tomas", "aisha", "rohan", "kavya",
)  # fmt: skip
LAST_NAMES = (
    "sharma", "iyer", "verma", "nair", "khan", "fernandes", "rao", "gupta",
    "mehta", "das", "patel", "singh", "chen", "novak",
)  # fmt: skip
# Card numbers published by payment providers for testing. They pass the
# Luhn check (like real cards) but can never be charged.
TEST_CARD_NUMBERS = (
    "4111111111111111",
    "5555555555554444",
    "4012888888881881",
    "378282246310005",
    "6011111111111117",
)
# Header of a JWT: base64 of {"alg":"HS256","typ":"JWT"}.
JWT_HEADER = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class Fake:
    """Fictional values, all drawn from one seeded random generator."""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng

    def hex(self, length: int) -> str:
        return f"{self.rng.getrandbits(4 * length):0{length}x}"

    def name(self) -> str:
        return f"{self.rng.choice(FIRST_NAMES)}.{self.rng.choice(LAST_NAMES)}"

    def email(self) -> str:
        """A customer's email (example.com is reserved for examples)."""
        return f"{self.name()}{self.rng.choice(('', '', str(self.rng.randint(1, 99))))}@example.com"

    def staff_email(self) -> str:
        """An employee's email at the fictional company (.example is reserved)."""
        return f"{self.name()}@abc-tech.example"

    def phone(self) -> str:
        return f"+1-555-01{self.rng.randint(0, 99):02d}"

    def card(self) -> str:
        return self.rng.choice(TEST_CARD_NUMBERS)

    def ip(self) -> str:
        """A public-looking client IP from the documentation ranges (RFC 5737)."""
        return f"{self.rng.choice(('203.0.113', '198.51.100'))}.{self.rng.randint(1, 254)}"

    def internal_ip(self) -> str:
        return f"10.{self.rng.randint(0, 40)}.{self.rng.randint(0, 255)}.{self.rng.randint(1, 254)}"

    def jwt(self, subject: str) -> str:
        payload = {"sub": subject, "iat": 1790000000 + self.rng.randint(0, 9_999_999)}
        body = _b64url(json.dumps(payload, separators=(",", ":")).encode())
        return f"{JWT_HEADER}.{body}.{_b64url(self.rng.randbytes(32))}"

    def api_token(self) -> str:
        return f"tok_fake_{self.hex(24)}"

    def trace_id(self) -> str:
        return self.hex(32)

    def request_id(self) -> str:
        h = self.hex(32)
        return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"

    def member_id(self) -> str:
        return f"M-{self.rng.randint(100000, 999999)}"

    def order_id(self) -> str:
        return f"ORD-{self.rng.randint(1000000, 9999999)}"

    def txn_id(self) -> str:
        return f"TXN-{self.hex(12).upper()}"

    def store(self) -> str:
        return f"S{self.rng.randint(101, 160)}"

    def amount(self) -> str:
        return f"{self.rng.randint(49, 25000)}.{self.rng.randint(0, 99):02d}"


def java_stack(
    exception: str,
    frames: Sequence[str],
    caused_by: str | None = None,
    cause_frames: Sequence[str] = (),
) -> str:
    """A Java-style stack trace, as printed under a log line."""
    lines = [exception, *(f"\tat {frame}" for frame in frames)]
    if caused_by:
        lines += [f"Caused by: {caused_by}", *(f"\tat {frame}" for frame in cause_frames)]
        lines.append(f"\t... {len(frames)} more")
    return "\n".join(lines)


def python_traceback(frames: Sequence[tuple[str, int, str, str]], exception: str) -> str:
    """A Python traceback. Frames are (file, line, function, code)."""
    lines = ["Traceback (most recent call last):"]
    for file, line, function, code in frames:
        lines += [f'  File "{file}", line {line}, in {function}', f"    {code}"]
    lines.append(exception)
    return "\n".join(lines)


# --- Files and events --------------------------------------------------------


@dataclass(frozen=True)
class LogFile:
    """One log file of a scenario, e.g. payment-gateway.log from two hosts."""

    name: str
    format: LogFormat
    service: str
    hosts: tuple[str, ...]
    noise: NoiseProfile
    logger: str = "app"  # logger prefix (Java package or Python module)
    thread: str = "http-nio-8080-exec-{n}"  # {n} becomes a number
    program: str = "app"  # syslog program name for noise from this service
    topic: str = "events"  # queue or database name used in noise messages
    paths: tuple[str, ...] = ("/api/v1/status", "/api/v1/items", "/health")
    noise_lines: int = 200


@dataclass
class Event:
    time: datetime
    level: Level
    message: str
    host: str
    logger: str
    thread: str
    program: str
    pid: int
    trace_id: str
    request_id: str
    fields: dict[str, object] = field(default_factory=dict)
    stack: str | None = None
    key: bool = False  # evidence for the planted root cause


Message = str | Callable[[Fake, int], str]
Fields = dict[str, object] | Callable[[Fake, int], dict[str, object]] | None


class LogBuilder:
    """Collects the events of one incident's log files (used by scenarios)."""

    def __init__(self, scenario: Scenario, start: datetime, seed: int) -> None:
        self.files = {file.name: file for file in scenario.files}
        self.start = start
        self.seed = seed
        self.code = scenario.code
        self.rng = random.Random(f"{seed}/{scenario.code}")
        self.fake = Fake(self.rng)
        self.events: dict[str, list[Event]] = {name: [] for name in self.files}
        self.quiet: dict[str, list[tuple[datetime, datetime]]] = {n: [] for n in self.files}
        self._pids: dict[tuple[str, str], int] = {}

    # -- used by scenarios --

    def add(
        self,
        file: str,
        minutes: float,
        level: Level,
        message: str,
        *,
        key: bool = False,
        fields: dict[str, object] | None = None,
        stack: str | None = None,
        host: str | None = None,
        logger: str | None = None,
        program: str | None = None,
        trace_id: str | None = None,
    ) -> Event:
        """Add one event `minutes` after the incident start (negative = before).

        Pass the same `trace_id` to events that belong to one request, as a
        real system would, so they can be correlated.
        """
        spec = self.files[file]
        time = self.start + timedelta(minutes=minutes, milliseconds=self.rng.randint(0, 999))
        event = self._event(spec, self.fake, time, level, message, host, logger, program)
        event.fields, event.stack, event.key = dict(fields or {}), stack, key
        if trace_id:
            event.trace_id = trace_id
        self.events[file].append(event)
        return event

    def repeat(
        self,
        file: str,
        start_minute: float,
        end_minute: float,
        count: int,
        level: Level,
        message: Message,
        *,
        fields: Fields = None,
        stack: str | None = None,
        stack_every: int = 0,
        key_first: bool = True,
        logger: str | None = None,
        program: str | None = None,
    ) -> None:
        """`count` events at random times in a range. The first one is evidence.

        `message` and `fields` may be functions of (fake, index), so each
        repetition can differ. The stack trace is attached to the first event
        and then to every `stack_every`-th one, as real logs often do.
        """
        offsets = sorted(self.rng.uniform(start_minute, end_minute) for _ in range(count))
        for index, minute in enumerate(offsets):
            text = message(self.fake, index) if callable(message) else message
            extra = fields(self.fake, index) if callable(fields) else fields
            with_stack = stack is not None and (
                index == 0 or (stack_every and index % stack_every == 0)
            )
            self.add(
                file,
                minute,
                level,
                text,
                key=key_first and index == 0,
                fields=extra,
                stack=stack if with_stack else None,
                logger=logger,
                program=program,
            )

    def silence(self, file: str, start_minute: float, end_minute: float) -> None:
        """No background noise in this time range (e.g. a crashed service)."""
        self.quiet[file].append(
            (
                self.start + timedelta(minutes=start_minute),
                self.start + timedelta(minutes=end_minute),
            )
        )

    # -- internals --

    def _event(
        self,
        spec: LogFile,
        fake: Fake,
        time: datetime,
        level: Level,
        message: str,
        host: str | None = None,
        logger: str | None = None,
        program: str | None = None,
    ) -> Event:
        host = host or fake.rng.choice(spec.hosts)
        program = program or spec.program
        return Event(
            time=time,
            level=level,
            message=message,
            host=host,
            logger=f"{spec.logger}.{logger}" if logger else spec.logger,
            thread=spec.thread.format(n=fake.rng.randint(1, 16)),
            program=program,
            pid=self._pid(fake, host, program),
            trace_id=fake.trace_id(),
            request_id=fake.request_id(),
        )

    def add_noise(self, window_start: datetime, window_end: datetime) -> None:
        """Background traffic for every file, spread over the window.

        Each file has its own random generator, so adding a planted event to a
        scenario doesn't change the noise.
        """
        for spec in self.files.values():
            fake = Fake(random.Random(f"{self.seed}/{self.code}/{spec.name}"))
            templates = NOISE[spec.noise]
            # Every template once (so each file has every kind of fake PII),
            # then weighted random picks.
            picks = [template for _, template in templates]
            weights = [weight for weight, _ in templates]
            picks += fake.rng.choices(picks, weights, k=max(0, spec.noise_lines - len(picks)))
            span = (window_end - window_start).total_seconds()
            for template in picks:
                time = window_start + timedelta(seconds=fake.rng.uniform(0, span))
                level, (logger, program), message, extra = template(fake, spec)
                if any(start <= time <= end for start, end in self.quiet[spec.name]):
                    continue
                event = self._event(spec, fake, time, level, message, None, logger, program)
                event.fields = extra
                self.events[spec.name].append(event)

    def _pid(self, fake: Fake, host: str, program: str) -> int:
        """Each program on a host keeps one process id, like a real server."""
        if (host, program) not in self._pids:
            self._pids[(host, program)] = fake.rng.randint(300, 32000)
        return self._pids[(host, program)]


# --- Background noise ----------------------------------------------------------
# A template returns (level, (logger class, syslog program or None), message,
# extra fields). Weights decide how often each one appears.

Noise = tuple[Level, tuple[str, str | None], str, dict[str, object]]
NoiseTemplate = Callable[[Fake, LogFile], Noise]


def _request(fake: Fake, spec: LogFile) -> Noise:
    path = fake.rng.choice(spec.paths)
    if path == "/health":
        method, status = "GET", 200
    else:
        method = fake.rng.choice(("GET", "GET", "GET", "POST"))
        status = fake.rng.choice((200,) * 12 + (201, 304, 401, 404))
    ms = fake.rng.randint(4, 180)
    return (
        "INFO",
        ("RequestLogger", None),
        f"{method} {path} {status} {ms}ms",
        {"client_ip": fake.ip()},
    )


def _app(level: Level, logger: str, message: str, **fields: object) -> Noise:
    """A noise line from an application (text or JSON logs)."""
    return level, (logger, None), message, fields


def _sys(program: str, message: str, level: Level = "INFO") -> Noise:
    """A noise line from a syslog program (cron, sshd, postgres, ...)."""
    return level, ("", program), message, {}


def _ms(f: Fake, top: int) -> str:
    return f"{f.rng.randint(1, top)}.{f.rng.randint(100, 999)} ms"


def _ssh_login(f: Fake, s: LogFile) -> Noise:
    user = f.rng.choice(("deploy", "ops"))
    fingerprint = _b64url(f.rng.randbytes(32))
    return _sys(
        "sshd",
        f"Accepted publickey for {user} from {f.ip()} port {f.rng.randint(30000, 65000)} "
        f"ssh2: ED25519 SHA256:{fingerprint}",
    )


def _job_done(f: Fake, s: LogFile) -> Noise:
    job = f.rng.choice(("cleanup", "metrics-rollup", "retry-dlq"))
    return _app("INFO", "Scheduler", f"Job {job} completed", took_ms=f.rng.randint(40, 4000))


NOISE: dict[NoiseProfile, list[tuple[int, NoiseTemplate]]] = {
    "web": [
        (30, _request),
        (8, lambda f, s: _app("INFO", "AuthService", "Login succeeded",
                              user=f.staff_email(), client_ip=f.ip())),
        (6, lambda f, s: _app("INFO", "CustomerService", "Customer lookup by phone",
                              phone=f.phone(), member_id=f.member_id())),
        (6, lambda f, s: _app("INFO", "PaymentService", "Payment authorised",
                              txn_id=f.txn_id(), card=f.card(), amount=f.amount(),
                              currency="INR")),
        (4, lambda f, s: _app("DEBUG", "AuthFilter", "Incoming request headers",
                              authorization=f"Bearer {f.jwt(f.staff_email())}")),
        (3, lambda f, s: _app("INFO", "ReceiptService", "E-receipt sent",
                              to=f.email(), store=f.store())),
        (5, lambda f, s: _app("INFO", "HealthCheck", "Health check OK")),
        (4, lambda f, s: _app("INFO", "CacheManager", "Cache refreshed",
                              entries=f.rng.randint(800, 9000), took_ms=f.rng.randint(20, 300))),
        # Harmless warnings and errors: real logs are never perfectly clean.
        (2, lambda f, s: _app("WARN", "RequestLogger",
                              f"Slow request {f.rng.choice(s.paths)} took "
                              f"{f.rng.randint(1200, 2600)}ms")),
        (1, lambda f, s: _app("ERROR", "MetricsReporter",
                              "Failed to push metrics batch, will retry in 30s")),
    ],
    "worker": [
        (30, lambda f, s: _app("INFO", "Consumer", f"Processed message from {s.topic}",
                               message_id=f.hex(16), duration_ms=f.rng.randint(3, 90))),
        (6, lambda f, s: _app("INFO", "Notifier", "Notification queued",
                              to=f.email(), template="order-update")),
        (5, lambda f, s: _app("INFO", "MemberSync", "Member profile synced",
                              member_id=f.member_id(), phone=f.phone())),
        (3, lambda f, s: _app("DEBUG", "Consumer", "Message payload",
                              payload=json.dumps({"member": f.member_id(), "email": f.email(),
                                                  "card": f.card()}))),
        (3, _job_done),
        (2, lambda f, s: _app("DEBUG", "HttpClient", "Calling partner API",
                              url="https://api.partner.example/v1/ping", api_key=f.api_token())),
        (1, lambda f, s: _app("WARN", "Consumer", "Message redelivered after visibility timeout",
                              message_id=f.hex(16))),
    ],
    "infra": [
        (10, lambda f, s: _sys("CRON", "(root) CMD (/usr/lib/sysstat/sa1 1 1)")),
        (3, lambda f, s: _sys("CRON", "(deploy) CMD (/opt/scripts/push-metrics.sh "
                                      f"--token {f.api_token()})")),
        (6, _ssh_login),
        (4, lambda f, s: _sys("systemd",
                              f"Started Session {f.rng.randint(1000, 9999)} of User deploy.")),
        (3, lambda f, s: _sys("chronyd", f"Selected source {f.internal_ip()}")),
        (3, lambda f, s: _sys("alert-relay",
                              f"Page sent to on-call {f.staff_email()} via SMS {f.phone()}")),
        (2, lambda f, s: _sys("kernel", f"[UFW BLOCK] IN=eth0 SRC={f.ip()} "
                                        f"DST={f.internal_ip()} PROTO=TCP DPT=22", "WARN")),
        (2, lambda f, s: _sys("sudo", "ops : TTY=pts/0 ; PWD=/home/ops ; USER=root ; "
                                      "COMMAND=/usr/bin/systemctl status node-agent")),
    ],
    "database": [
        (15, lambda f, s: _sys("postgres",
                               f"[{f.rng.randint(1, 99)}-1] LOG:  duration: {_ms(f, 40)}  "
                               f"statement: SELECT id, status FROM {s.topic}_items "
                               f"WHERE id = {f.rng.randint(1000, 999999)}")),
        (5, lambda f, s: _sys("postgres",
                              f"LOG:  connection authorized: user=app database={s.topic} "
                              f"application_name={f.rng.choice(('api', 'worker', 'reports'))}")),
        (3, lambda f, s: _sys("postgres",
                              f"LOG:  duration: {_ms(f, 30)}  statement: SELECT * FROM "
                              f"customers WHERE email = '{f.email()}'")),
        (2, lambda f, s: _sys("postgres",
                              f"LOG:  duration: {_ms(f, 30)}  statement: UPDATE customers "
                              f"SET phone = '{f.phone()}' "
                              f"WHERE id = {f.rng.randint(1000, 99999)}")),
        (3, lambda f, s: _sys("postgres",
                              f"LOG:  checkpoint complete: wrote {f.rng.randint(200, 4000)} "
                              "buffers")),
        (2, lambda f, s: _sys("CRON", "(postgres) CMD (/usr/local/bin/pg_backup.sh "
                                      f"--upload-token {f.api_token()})")),
        (1, lambda f, s: _sys("postgres",
                              f'LOG:  automatic vacuum of table "{s.topic}.public.audit": '
                              "index scans: 1")),
    ],
}  # fmt: skip


# --- Rendering -------------------------------------------------------------------


def _iso_ms(time: datetime) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S") + f".{time.microsecond // 1000:03d}Z"


def _key_values(fields: dict[str, object]) -> str:
    return "".join(f" {name}={value}" for name, value in fields.items())


def render(event: Event, spec: LogFile) -> list[str]:
    """The line(s) of one event in the file's format. Stack traces add lines."""
    if spec.format == "jsonl":
        record: dict[str, object] = {
            "timestamp": _iso_ms(event.time),
            "level": event.level,
            "service": spec.service,
            "host": event.host,
            "logger": event.logger,
            "thread": event.thread,
            "trace_id": event.trace_id,
            "request_id": event.request_id,
            "message": event.message,
            **event.fields,
        }
        if event.stack:
            record["stack_trace"] = event.stack
        return [json.dumps(record, ensure_ascii=False)]

    if spec.format == "text":
        # Logback/Log4j style: time, level, [thread], logger, [trace ids] - message
        time = event.time.strftime("%Y-%m-%d %H:%M:%S") + f",{event.time.microsecond // 1000:03d}"
        line = (
            f"{time} {event.level:<5} [{event.thread}] {event.logger} "
            f"[trace={event.trace_id} req={event.request_id}] - "
            f"{event.message}{_key_values(event.fields)}"
        )
        return [line, *(event.stack.splitlines() if event.stack else [])]

    # syslog (rsyslog's precise timestamp format): time host program[pid]: message
    time = event.time.strftime("%Y-%m-%dT%H:%M:%S") + f".{event.time.microsecond:06d}+00:00"
    line = f"{time} {event.host} {event.program}[{event.pid}]: {event.message}"
    return [line + _key_values(event.fields)]


# --- Putting it together -----------------------------------------------------------


@dataclass
class GeneratedLogs:
    files: dict[str, str]  # path relative to the logs folder -> content
    manifest: dict[str, object]


def window(incident: SampleIncident) -> tuple[datetime, datetime, datetime]:
    """(incident start, first log time, last log time)."""
    if incident.started_at is None:
        raise ValueError(f"{incident.external_ref} needs a started_at to generate logs")
    start = incident.started_at
    detected = incident.detected_at or start
    end = max(detected, start + timedelta(minutes=30)) + timedelta(minutes=40)
    if incident.resolved_at is not None:
        end = max(end, incident.resolved_at + timedelta(minutes=20))
    return start, start - timedelta(minutes=45), end


def generate_logs(
    incidents: Sequence[SampleIncident],
    scenarios: dict[str, Scenario],
    seed: int = DEFAULT_SEED,
    *,
    stop_after_detection: bool = False,
) -> GeneratedLogs:
    """Build every incident's log files and the manifest, in memory.

    `stop_after_detection=True` ends the logs 30 minutes after the incident
    was detected, as if they were collected while it was still open. The
    evaluation scenarios use it, so their logs don't give away the fix.
    """
    files: dict[str, str] = {}
    manifest_incidents: dict[str, object] = {}

    for incident in incidents:
        scenario = scenarios.get(incident.external_ref)
        if scenario is None:
            raise ValueError(f"No log scenario for {incident.external_ref} (see scenarios.py)")
        start, first, last = window(incident)
        if stop_after_detection:
            last = min(last, max(incident.detected_at or start, start) + COLLECTED_AFTER)
        builder = LogBuilder(scenario, start, seed)
        scenario.plant(builder)
        builder.add_noise(first, last)

        file_entries = []
        for spec in scenario.files:
            events = sorted(builder.events[spec.name], key=lambda event: event.time)
            if stop_after_detection:
                events = [event for event in events if event.time <= last]
            lines: list[str] = []
            key_lines: list[int] = []
            for event in events:
                if event.key:
                    key_lines.append(len(lines) + 1)  # line numbers start at 1
                lines += render(event, spec)
            path = f"{incident.external_ref}/{spec.name}"
            files[path] = "\n".join(lines) + "\n"
            file_entries.append(
                {
                    "path": path,
                    "format": spec.format,
                    "service": spec.service,
                    "hosts": list(spec.hosts),
                    "lines": len(lines),
                    "key_lines": key_lines,
                }
            )

        manifest_incidents[incident.external_ref] = {
            "planted_root_cause": scenario.root_cause,
            "signature": scenario.signature,
            "window": {"from": _iso_ms(first), "to": _iso_ms(last)},
            "files": file_entries,
        }

    manifest = {
        "notice": "Synthetic logs for fictional incidents. All names, emails, phone numbers, "
        "card numbers (public test numbers), IP addresses and tokens are fake.",
        "generator": "python -m app.scripts.generate_logs",
        "seed": seed,
        "incidents": manifest_incidents,
    }
    return GeneratedLogs(files=files, manifest=manifest)


def manifest_text(manifest: dict[str, object]) -> str:
    return json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"


def write_logs(result: GeneratedLogs, out_dir: Path) -> None:
    """Write the files and manifest.json (always LF line endings, UTF-8)."""
    for relative, content in result.files.items():
        path = out_dir / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
    (out_dir / "manifest.json").write_text(
        manifest_text(result.manifest), encoding="utf-8", newline="\n"
    )
