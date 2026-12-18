"""Choose the right parser for a file by looking at its first lines."""

from collections.abc import Iterable
from itertools import islice

from app.preprocessing.parsers.base import LogParser
from app.preprocessing.parsers.jsonl import JsonLinesParser
from app.preprocessing.parsers.raw import RawParser
from app.preprocessing.parsers.syslog import SyslogParser
from app.preprocessing.parsers.text_pattern import TextPatternParser

SAMPLE_LINES = 50
# A format must fit at least half of the sampled event lines to be chosen.
MIN_SCORE = 0.5

# Tried in this order; on a tie the earlier one wins.
PARSERS: tuple[LogParser, ...] = (JsonLinesParser(), SyslogParser(), TextPatternParser())
FALLBACK = RawParser()
BY_NAME: dict[str, LogParser] = {parser.name: parser for parser in (*PARSERS, FALLBACK)}


def detect_parser(lines: Iterable[str]) -> LogParser:
    """The parser whose format best fits the first 50 lines (raw if none fits)."""
    sample = [line.rstrip("\r\n") for line in islice(lines, SAMPLE_LINES)]
    best, best_score = FALLBACK, 0.0
    for parser in PARSERS:
        score = parser.detect(sample)
        if score > best_score:
            best, best_score = parser, score
    return best if best_score >= MIN_SCORE else FALLBACK
