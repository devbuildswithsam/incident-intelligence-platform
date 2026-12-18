"""Redaction: replace personal data and secrets with placeholders.

Nothing from a log or document may reach an LLM or embedding provider
without going through here first. Example:

    redactor = Redactor()
    result = redactor.redact("Notification to=li.gupta9@example.com card=4111111111111111")
    result.text    # "Notification to=<EMAIL_1> card=<CARD_1>"
    result.counts  # {"email": 1, "card": 1}

Placeholders are **consistent**: one Redactor gives the same value the same
placeholder every time, so `<EMAIL_1>` in one line and `<EMAIL_1>` in another
are the same person. The AI can still follow "this customer" through an
incident without ever seeing who it is. Use one Redactor per investigation.

The rules are ordinary regular expressions, applied in a fixed order: secrets
first (a token can contain an "@" that looks like an email), then emails,
card numbers, phone numbers, optionally IP addresses, then custom rules from
the settings. Each rule is written to avoid look-alikes: timestamps, order
ids, UUIDs, trace ids, durations and amounts must stay as they are.
"""

import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

# --- Patterns ---------------------------------------------------------------------

# A JSON Web Token: three base64url parts, the first two starting with "eyJ" ('{"').
JWT = re.compile(r"\beyJ[\w-]{5,4096}\.eyJ[\w-]{5,8192}\.[\w-]{10,2048}")

# API keys with a well-known shape.
KNOWN_TOKENS = re.compile(
    r"\b(?:"
    r"(?:sk|pk|rk|tok)_(?:live|test|fake)_[A-Za-z0-9]{8,}"  # Stripe-style keys
    r"|gh[pousr]_[A-Za-z0-9]{30,}"  # GitHub tokens
    r"|github_pat_[A-Za-z0-9_]{30,}"
    r"|AKIA[0-9A-Z]{16}"  # AWS access key ids
    r"|xox[abprs]-[A-Za-z0-9-]{10,}"  # Slack tokens
    r"|AIza[0-9A-Za-z_-]{35}"  # Google API keys
    r")\b"
)

# "Authorization: Bearer abc..." / "Basic dXNlcjpwYXNz": keep the word, hide the value.
# The value must contain a digit or an inner capital letter (tokens and base64
# do; words don't), so "Basic authentication failed" stays as it is.
AUTH_HEADER = re.compile(
    r"\b(?:Bearer|Basic)\s+(?P<value>(?=\S*\d|\S+[A-Z])[A-Za-z0-9._~+/=-]{8,})"
)

# Names of fields that hold secrets, e.g. password=..., "api_key": "...", --token ...
# Every repeated part has an upper bound ({0,40}, {1,64}, ...). Without one, a
# long run of look-alike characters ("a.a.a.a..." with no "@") makes the regex
# engine retry from every position: quadratic time, minutes for one long line
# (found by the security tests, OPS-89).
_SECRET_NAME = (
    r"[\w.-]{0,40}?(?:password|passwd|passphrase|secret|token|api[_-]?key|apikey|access[_-]?key"
    r"|private[_-]?key|credentials?|session[_-]?id|cookie)"
)
# The value: up to the next space, quote, comma, bracket, backtick (Markdown
# code)... Never an existing placeholder ("<JWT_1>"), so a value isn't
# redacted twice.
_SECRET_VALUE = r"(?P<value>[^\s\"'`,;&<>(){}\[\]]+)"
KEY_VALUE_SECRET = re.compile(
    rf"(?<![\w-])\"?{_SECRET_NAME}\"?\s*[:=]\s*\"?" + _SECRET_VALUE,
    re.IGNORECASE,
)
FLAG_SECRET = re.compile(rf"(?<!\S)--?{_SECRET_NAME}(?:=|\s+)" + _SECRET_VALUE, re.IGNORECASE)

# An email's local part is at most 64 characters, a domain label 63 (RFC 5321).
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]{1,64}@(?:[A-Za-z0-9-]{1,63}\.){1,10}[A-Za-z]{2,24}\b")

# 13-19 digits, optionally in groups split by spaces or dashes. Checked further
# in code: a known card prefix and the Luhn checksum.
CARD_CANDIDATE = re.compile(r"(?<![\w-])\d(?:[ -]?\d){12,18}(?![\w-])")
# Visa 4, Mastercard 51-55 / 2221-2720, Amex 34/37, Discover 6011/644-649/65,
# Diners 30/36/38, JCB 35. Epoch milliseconds (17..., 18...) don't qualify.
CARD_PREFIX = re.compile(r"^(?:4|5[1-5]|2[2-7]|3[0478]|35|6(?:011|4[4-9]|5))")

# Phone numbers: international ("+1-555-0146", "+44 20 7946 0958") or the
# North American "(555) 014-6000" / "555-014-6000" shape. Dates (2026-11-28),
# times, UUIDs and "+05:30" time-zone offsets don't fit.
PHONE = re.compile(
    r"(?<![\w+])\+\d{1,3}(?:[ .-]?\(?\d{1,4}\)?){1,5}(?![\w:])"
    r"|(?<![\w-])\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?![\w-])"
)
PHONE_MIN_DIGITS, PHONE_MAX_DIGITS = 7, 15

_OCTET = r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)"
IPV4 = re.compile(rf"(?<![\w.]){_OCTET}(?:\.{_OCTET}){{3}}(?!\.?\d)(?![\w])")


def luhn_valid(digits: str) -> bool:
    """The checksum every real card number passes (it catches typos).

    From the right, double every second digit (subtract 9 if that's over 9),
    add everything up: the total must end in 0.
    """
    total = 0
    for position, char in enumerate(reversed(digits)):
        digit = int(char)
        if position % 2 == 1:
            digit = digit * 2 - 9 if digit > 4 else digit * 2
        total += digit
    return total % 10 == 0


def _is_card(candidate: str) -> bool:
    digits = re.sub(r"[ -]", "", candidate)
    separators = set(re.findall(r"[ -]", candidate))
    return (
        13 <= len(digits) <= 19
        and len(separators) <= 1  # "4111 1111-1111 1111" is not how cards are written
        and CARD_PREFIX.match(digits) is not None
        and luhn_valid(digits)
    )


def _is_phone(candidate: str) -> bool:
    return PHONE_MIN_DIGITS <= sum(char.isdigit() for char in candidate) <= PHONE_MAX_DIGITS


# --- Rules --------------------------------------------------------------------------


@dataclass(frozen=True)
class Rule:
    """One kind of sensitive value.

    `kind` names the placeholder (<KIND_1>) and the count. If the pattern has
    a group named "value", only that part is replaced and the rest (such as
    "password=") is kept. `check` can reject a match the pattern alone can't.
    """

    kind: str
    pattern: re.Pattern[str]
    check: Callable[[str], bool] | None = None


BUILT_IN_RULES: tuple[Rule, ...] = (
    Rule("JWT", JWT),
    Rule("TOKEN", KNOWN_TOKENS),
    Rule("TOKEN", AUTH_HEADER),
    Rule("SECRET", FLAG_SECRET),
    Rule("SECRET", KEY_VALUE_SECRET),
    Rule("EMAIL", EMAIL),
    Rule("CARD", CARD_CANDIDATE, _is_card),
    Rule("PHONE", PHONE, _is_phone),
)
IP_RULE = Rule("IP", IPV4)

_KIND = re.compile(r"^[A-Z][A-Z0-9_]{0,29}$")

# The start of a placeholder that lost its end ("<EMAIL_", "<TOK", "<"), at the
# very end of a text that was cut short.
_PARTIAL_PLACEHOLDER = re.compile(r"<(?:[A-Z][A-Z0-9_]*)?\Z")


def drop_partial_placeholder(text: str) -> str:
    """Remove half a placeholder from the end of a shortened text.

    Shortening must happen **after** redaction (a secret cut in half may no
    longer match its pattern, and the visible half would leak). Then the cut
    can still land inside a placeholder: "to=<EMAIL_1>" cut to "to=<EMAIL_".
    That half says nothing secret, but it looks broken and could be mistaken
    for a real value, so it is dropped: "to=".
    """
    return _PARTIAL_PLACEHOLDER.sub("", text)


def custom_rule(name: str, pattern: str) -> Rule:
    """A rule from the settings. Raises ValueError for a bad name or pattern."""
    kind = name.strip().upper()
    if not _KIND.match(kind):
        raise ValueError(
            f"Redaction rule name {name!r} must be letters, digits or _ (max 30), "
            "starting with a letter."
        )
    try:
        compiled = re.compile(pattern)
    except re.error as error:
        raise ValueError(f"Redaction rule {kind}: invalid pattern ({error}).") from error
    if compiled.match(""):
        raise ValueError(f"Redaction rule {kind}: the pattern must not match empty text.")
    return Rule(kind, compiled)


# --- The redactor ---------------------------------------------------------------------


@dataclass
class RedactionResult:
    text: str
    counts: dict[str, int] = field(default_factory=dict)  # {"email": 2, "card": 1}

    @property
    def redacted(self) -> bool:
        return bool(self.counts)


class Redactor:
    """Redacts text, remembering placeholders across calls (one per investigation)."""

    def __init__(self, redact_ips: bool = False, custom_rules: Iterable[Rule] = ()) -> None:
        self.rules: tuple[Rule, ...] = (
            *BUILT_IN_RULES,
            *((IP_RULE,) if redact_ips else ()),
            *custom_rules,
        )
        self._placeholders: dict[tuple[str, str], str] = {}
        self._next_number: Counter[str] = Counter()
        self.totals: Counter[str] = Counter()  # everything this redactor replaced

    @classmethod
    def from_settings(cls, settings: Any = None) -> "Redactor":
        """A redactor configured from the app settings (REDACTION_*)."""
        if settings is None:
            from app.core.config import get_settings

            settings = get_settings()
        rules = [custom_rule(rule.name, rule.pattern) for rule in settings.redaction_custom_rules]
        return cls(redact_ips=settings.redaction_redact_ips, custom_rules=rules)

    def placeholder(self, kind: str, value: str) -> str:
        key = (kind, value)
        if key not in self._placeholders:
            self._next_number[kind] += 1
            self._placeholders[key] = f"<{kind}_{self._next_number[kind]}>"
        return self._placeholders[key]

    def originals(self) -> dict[str, str]:
        """{placeholder: original value}. Stays local: never send it to a provider."""
        return {placeholder: value for (_, value), placeholder in self._placeholders.items()}

    def redact(self, text: str) -> RedactionResult:
        counts: Counter[str] = Counter()
        for rule in self.rules:
            text = rule.pattern.sub(
                lambda match, rule=rule: self._replace(rule, match, counts), text
            )
        self.totals.update(counts)
        return RedactionResult(text, dict(counts))

    def redact_value(self, value: Any) -> Any:
        """Redact every string inside a JSON-like value (dicts, lists), keys included."""
        if isinstance(value, str):
            return self.redact(value).text
        if isinstance(value, dict):
            return {self.redact_value(key): self.redact_value(item) for key, item in value.items()}
        if isinstance(value, list | tuple):
            return [self.redact_value(item) for item in value]
        return value

    def _replace(self, rule: Rule, match: re.Match[str], counts: Counter[str]) -> str:
        whole = match.group(0)
        has_value = "value" in rule.pattern.groupindex and match.group("value") is not None
        secret = match.group("value") if has_value else whole
        if rule.check is not None and not rule.check(secret):
            return whole  # a look-alike: leave it
        counts[rule.kind.lower()] += 1
        if not has_value:
            return self.placeholder(rule.kind, secret)
        # Keep the text around the value ("password=" stays, only the value goes).
        start, end = match.start("value") - match.start(), match.end("value") - match.start()
        return whole[:start] + self.placeholder(rule.kind, secret) + whole[end:]
