r"""Show what Incident Intelligence's redaction does to a few lines, with the rules in your settings.

Runs inside the backend (it uses Incident Intelligence's own redactor and settings), with
the script read from standard input:

    docker compose exec -T backend python - < examples/redaction/try_rules.py

Without Docker, from backend/ (PowerShell: Get-Content ..\examples
edaction	ry_rules.py | uv run python -):

    uv run python - < ../examples/redaction/try_rules.py
    uv run python - "EMP-123456 restarted the job" < ../examples/redaction/try_rules.py
"""

import sys

from app.core.config import get_settings
from app.preprocessing.redaction import Redactor

SAMPLE = [  # fictional values only
    "2026-11-03 01:00:41 ERROR payment failed for anna.k@example.com card 4111 1111 1111 1111",
    "2026-11-03 01:00:42 WARN  EMP-104233 changed db.pool.max_size on pay-db-01.corp.example.com",
    "2026-11-03 01:00:43 INFO  renewal of contract CTR-NL-20931 queued, password=NotARealOne-2026",
]

settings = get_settings()
names = [rule.name for rule in settings.redaction_custom_rules] or ["(none)"]
print(f"Custom rules from REDACTION_CUSTOM_RULES: {', '.join(names)}\n")

redactor = Redactor.from_settings(settings)
for line in sys.argv[1:] or SAMPLE:
    result = redactor.redact(line)
    print(f"  {line}\n->{result.text[1:] if result.text.startswith(' ') else ' ' + result.text}\n")
print("Placeholders are numbered per investigation; the originals never leave Incident Intelligence.")
