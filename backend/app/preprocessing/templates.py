"""Message templates: the fixed text of a log message, with variable parts masked.

    Timeout after 30000 ms for order ORD-1234567
 -> Timeout after <NUM> ms for order <ID>

    could not extend file "base/16384/2601": No space left on device
 -> could not extend file <STR>: No space left on device

Two messages with the same template are "the same error" happening again, so
grouping by template turns thousands of lines into a short list of problems.

The rules are deliberately simple, so a template can always be explained:
1. redaction placeholders (<EMAIL_3>) lose their number  -> <EMAIL>
2. quoted text                                             -> <STR>
3. emails, UUIDs, IP addresses (with port), URLs           -> <EMAIL>, <UUID>, <IP>, <URL>
4. the value of key=value pairs                            -> key=<VAR>
5. any remaining word with a digit in it: only digits      -> <NUM>, otherwise -> <ID>
   (hex ids, ORD-1234567, 30000ms, S114, base/16384/2601, ...)
"""

import re

MAX_TEMPLATE_LENGTH = 1000

_STEPS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"<([A-Z][A-Z0-9_]*?)_\d+>"), r"<\1>"),
    (re.compile(r"\"[^\"\n]*\"|'[^'\n]*'"), "<STR>"),
    # Bounded repeats ({1,64}, ...) keep these linear on long lines (OPS-89).
    (
        re.compile(r"\b[A-Za-z0-9._%+-]{1,64}@(?:[A-Za-z0-9-]{1,63}\.){1,10}[A-Za-z]{2,24}\b"),
        "<EMAIL>",
    ),
    (re.compile(r"\b[a-z][a-z0-9+.-]{0,30}://[^\s\"'<>]+", re.IGNORECASE), "<URL>"),
    (
        re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I),
        "<UUID>",
    ),
    (re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?(?![\w.])"), "<IP>"),
    # key=value -> key=<VAR> (the value is whatever runs to the next space).
    (re.compile(r"(?<![\w.-])([A-Za-z_][\w.-]{0,100})=(?!<[A-Z]+>)[^\s,;]+"), r"\1=<VAR>"),
)
# A "word": no spaces or punctuation that separates words in messages. Each
# word is matched once and checked for a digit in Python: a pattern like
# "[^ ]*\d[^ ]*" would rescan a long digit-free word from every position.
_WORD = re.compile(r"[^\s=:,;()\[\]{}<>\"']+")
_DIGIT = re.compile(r"\d")
_NUMBER = re.compile(r"[+-]?\d+(?:[.,]\d+)*%?")
_SPACES = re.compile(r"\s+")


def _mask_word(match: re.Match[str]) -> str:
    word = match.group(0)
    if not _DIGIT.search(word):
        return word
    return "<NUM>" if _NUMBER.fullmatch(word) else "<ID>"


def message_template(message: str) -> str:
    """The message with its variable parts replaced by <NUM>, <ID>, <STR>, ..."""
    template = message
    for pattern, replacement in _STEPS:
        template = pattern.sub(replacement, template)
    template = _WORD.sub(_mask_word, template)
    template = _SPACES.sub(" ", template).strip()
    if len(template) <= MAX_TEMPLATE_LENGTH:
        return template
    # Cut between words, not inside one (OPS-57): a value cut in half (an
    # unmasked token, say) could no longer be recognised by redaction later.
    head = template[: MAX_TEMPLATE_LENGTH + 1]
    return head.rsplit(" ", 1)[0] if " " in head else head[:MAX_TEMPLATE_LENGTH]
