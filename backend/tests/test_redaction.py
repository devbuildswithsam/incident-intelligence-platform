"""Tests for redaction of personal data and secrets (OPS-20). No database needed.

Three groups:
- each rule catches what it should
- look-alikes that must NOT be redacted (timestamps, ids, amounts, ...)
- every sample log: all planted fake PII is gone, nothing else changed
"""

import re

import pytest
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.preprocessing.redaction import Redactor, custom_rule, luhn_valid
from app.sample_logs.generator import TEST_CARD_NUMBERS

SAMPLE_LOGS = get_settings().sample_data_dir / "logs"
JWT = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJzdWIiOiJwcml5YS5ndXB0YUBhYmMtdGVjaC5leGFtcGxlIiwiaWF0IjoxNzk2MTMyMDAyfQ."
    "4ttmurGdBWXOJNSobg4OmLK56jsDvVwplHukKPzc2JQ"
)


def redact(text: str, **options) -> str:
    return Redactor(**options).redact(text).text


# --- What must be redacted -----------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Emails
        ("to=li.gupta9@example.com template=x", "to=<EMAIL_1> template=x"),
        ('"user": "priya.shah@abc-tech.example"', '"user": "<EMAIL_1>"'),
        ("Mail <a.b+tag@mail.co.uk>.", "Mail <<EMAIL_1>>."),
        # Phone numbers
        ("phone=+1-555-0146 member_id=M-1", "phone=<PHONE_1> member_id=M-1"),
        ("call +44 20 7946 0958 now", "call <PHONE_1> now"),
        ("call (555) 014-6000 now", "call <PHONE_1> now"),
        ("call 555-014-6000 now", "call <PHONE_1> now"),
        # Card numbers (public test numbers), plain or grouped
        ("card=4111111111111111 amount=42.10", "card=<CARD_1> amount=42.10"),
        ("card 4111 1111 1111 1111.", "card <CARD_1>."),
        ("amex 3782-822463-10005", "amex <CARD_1>"),
        # Tokens and keys
        (f"token={JWT}", "token=<JWT_1>"),
        (f"Authorization: Bearer {JWT}", "Authorization: Bearer <JWT_1>"),
        ("authorization=Bearer abc123def456ghi", "authorization=Bearer <TOKEN_1>"),
        ("Authorization: Basic dXNlcjpwYXNzMTIz", "Authorization: Basic <TOKEN_1>"),
        ("api_key=tok_fake_64a0dde11eef17f8dba58d6d", "api_key=<TOKEN_1>"),
        ("key sk_live_51Habcdefgh12345678", "key <TOKEN_1>"),
        ("aws AKIAIOSFODNN7EXAMPLE id", "aws <TOKEN_1> id"),
        ("gh ghp_" + "a" * 36, "gh <TOKEN_1>"),
        # Secrets in key=value pairs, JSON and command-line flags
        ("password=hunter2 user=bob", "password=<SECRET_1> user=bob"),
        ("db_password: s3cr3t!", "db_password: <SECRET_1>"),
        ('{"client_secret": "abc-123"}', '{"client_secret": "<SECRET_1>"}'),
        ("PASSWD=Abc123", "PASSWD=<SECRET_1>"),
        ("x.api-key=xyz987", "x.api-key=<SECRET_1>"),
        ("pg_backup.sh --upload-token abc999 --v", "pg_backup.sh --upload-token <SECRET_1> --v"),
        ("run --password=pa55", "run --password=<SECRET_1>"),
        ("ctx session_id=9f8e7d ok", "ctx session_id=<SECRET_1> ok"),
        # Markdown inline code: the closing backtick stays (OPS-38)
        ("key `api_key=ak_fake_5b1e9c77d2` here", "key `api_key=<SECRET_1>` here"),
        ("Set-Cookie: session_id=9f8e7d", "Set-Cookie: <SECRET_1>"),  # the whole cookie
    ],
)
def test_redacts(text, expected):
    assert redact(text) == expected


def test_ip_addresses_only_when_enabled():
    text = "client_ip=203.0.113.150 node 10.12.255.3, gw 192.168.0.1."
    assert redact(text) == text
    assert redact(text, redact_ips=True) == "client_ip=<IP_1> node <IP_2>, gw <IP_3>."


# --- What must NOT be redacted -------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "2026-10-02 03:20:41,157 ERROR [worker-11] c.a.Exporter - failed",
        "2026-10-02T02:27:56.131117+00:00 rpt-db-02 postgres[22551]: LOG: ok",
        "2026-10-02T08:50:00+05:30 offset time",
        "order ORD-2026-000123 and ORD-1234567, member M-133638, store S114",
        "txn_id=TXN-98BC678AA83C trace=42a00e22c42e37b1825722c2e30da24d",
        "req=b95f9e43-f8ba-63fd-2c54-35477b7dfbaa message_id=7f80a273c278b9bf",
        "uuid 123e4567-e89b-12d3-a456-426614174000",
        "duration_ms=59 took 1800s amount=24999.99 retry after 1800s",
        "epoch_ms=1790000000123 epoch=1796132002",
        "version 1.2.3.4 of the agent, build 2026.11.28",
        "phone_verified=true tokens_used=1200 max_tokens=4096",
        "Token validation failed; Basic authentication not allowed",
        "password reset requested for member M-1",
        "java.lang.NullPointerException at Foo.bar(Foo.java:120)",
        "HTTP 503 after 30000 ms; queue depth +25% (from 1200 to 1500)",
        "1234567890123456 is not a card (fails the Luhn check)",
        "sshd[123]: Accepted publickey for ops from 10.0.0.1 port 51234 ssh2",
        "range 2026-11-28..2026-11-30, page 3 of 12",
        "user@localhost login (no domain)",
    ],
)
def test_does_not_over_redact(text):
    result = Redactor().redact(text)
    assert result.text == text
    assert result.counts == {}
    assert not result.redacted


def test_luhn():
    assert all(luhn_valid(number) for number in TEST_CARD_NUMBERS)
    assert not luhn_valid("4111111111111112")


# --- Placeholders and counts -------------------------------------------------------------


def test_same_value_same_placeholder_across_calls():
    redactor = Redactor()
    first = redactor.redact("to=a@example.com cc=b@example.com")
    second = redactor.redact("from=b@example.com card=4111111111111111 to=a@example.com")

    assert first.text == "to=<EMAIL_1> cc=<EMAIL_2>"
    assert second.text == "from=<EMAIL_2> card=<CARD_1> to=<EMAIL_1>"
    assert first.counts == {"email": 2}
    assert second.counts == {"email": 2, "card": 1}
    assert redactor.totals == {"email": 4, "card": 1}
    assert redactor.originals() == {
        "<EMAIL_1>": "a@example.com",
        "<EMAIL_2>": "b@example.com",
        "<CARD_1>": "4111111111111111",
    }


def test_separate_redactors_do_not_share_placeholders():
    assert redact("x a@example.com") == redact("x b@example.com") == "x <EMAIL_1>"


def test_redact_value_handles_json_like_data():
    redactor = Redactor()
    data = {"to": "a@example.com", "items": [{"card": "4111111111111111"}, 3, None], "ok": True}
    assert redactor.redact_value(data) == {
        "to": "<EMAIL_1>",
        "items": [{"card": "<CARD_1>"}, 3, None],
        "ok": True,
    }


# --- Custom rules and settings ---------------------------------------------------------------


def test_custom_rule():
    redactor = Redactor(custom_rules=[custom_rule("employee_id", r"\bEMP-\d{6}\b")])
    result = redactor.redact("approved by EMP-123456 and EMP-123456, not EMP-12")
    assert result.text == "approved by <EMPLOYEE_ID_1> and <EMPLOYEE_ID_1>, not EMP-12"
    assert result.counts == {"employee_id": 2}


def test_custom_rule_with_value_group_keeps_the_rest():
    rule = custom_rule("PIN", r"pin=(?P<value>\d{4})")
    assert Redactor(custom_rules=[rule]).redact("pin=1234 ok").text == "pin=<PIN_1> ok"


@pytest.mark.parametrize(
    ("name", "pattern", "message"),
    [
        ("bad name!", r"\d+", "must be letters"),
        ("OK", r"(unclosed", "invalid pattern"),
        ("EMPTY", r"\d*", "must not match empty text"),
    ],
)
def test_invalid_custom_rules(name, pattern, message):
    with pytest.raises(ValueError, match=message):
        custom_rule(name, pattern)


def test_settings_from_environment(monkeypatch):
    monkeypatch.setenv("REDACTION_REDACT_IPS", "true")
    monkeypatch.setenv(
        "REDACTION_CUSTOM_RULES", r'[{"name": "EMPLOYEE_ID", "pattern": "\\bEMP-\\d{6}\\b"}]'
    )
    redactor = Redactor.from_settings(Settings())
    assert redactor.redact("EMP-123456 from 10.0.0.1").text == "<EMPLOYEE_ID_1> from <IP_1>"


def test_invalid_rule_in_settings_fails_at_startup(monkeypatch):
    monkeypatch.setenv("REDACTION_CUSTOM_RULES", '[{"name": "X", "pattern": "(oops"}]')
    with pytest.raises(ValidationError, match="invalid pattern"):
        Settings()


def test_defaults_redact_no_ips_and_have_no_custom_rules():
    settings = Settings()
    assert settings.redaction_redact_ips is False
    assert settings.redaction_custom_rules == []


# --- Every sample log -------------------------------------------------------------------------

PLANTED = re.compile(
    r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.(?:com|example)\b"  # emails
    r"|\+1-555-01\d\d"  # phone numbers
    r"|tok_fake_|eyJ"  # tokens and JWTs
    r"|" + "|".join(TEST_CARD_NUMBERS)
)
SAMPLE_FILES = sorted(p for p in SAMPLE_LOGS.rglob("*") if p.suffix in (".log", ".jsonl"))


@pytest.mark.parametrize("path", SAMPLE_FILES, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_sample_logs_have_no_planted_pii_left(path):
    redactor = Redactor()
    lines = path.read_text(encoding="utf-8").splitlines()
    redacted = [redactor.redact(line).text for line in lines]

    leftovers = [line for line in redacted if PLANTED.search(line)]
    assert leftovers == []
    assert len(redacted) == len(lines)  # one line in, one line out

    # Only planted values were replaced: no timestamps, ids or other evidence.
    for placeholder, value in redactor.originals().items():
        assert PLANTED.match(value), (placeholder, value)
    # Lines keep their leading timestamp (text and syslog files).
    for before, after in zip(lines, redacted, strict=True):
        if before[:4].isdigit():
            assert after[:19] == before[:19]


def test_sample_logs_contain_each_kind_of_pii():
    """The corpus really tests every rule (it isn't passing because it's empty)."""
    redactor = Redactor()
    for path in SAMPLE_FILES:
        redactor.redact(path.read_text(encoding="utf-8"))
    assert {"email", "phone", "card", "jwt", "token"} <= set(redactor.totals)
