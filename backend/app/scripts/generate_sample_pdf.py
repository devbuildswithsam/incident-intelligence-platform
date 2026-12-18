"""Generate the sample PDF in sample_data/documents/ (OPS-38).

    uv run python -m app.scripts.generate_sample_pdf            # writes the file
    uv run python -m app.scripts.generate_sample_pdf --check    # exit 1 if it differs

A short, fictional past RCA report for INC-10006 (loyalty consumer out of
memory), three pages with a repeated header and a "Page n of 3" footer, so
text extraction, header/footer removal and page numbers can be tested. It
contains fake personal data (an email, a phone number, a token, an IP) on
purpose, so redaction has something to catch. Everything here is fictional.

The PDF is committed. A test checks that it matches this script's output.
"""

import argparse
import sys
from pathlib import Path

from app.core.config import get_settings
from app.sample_docs.simple_pdf import PdfPage, build_pdf

FILE_NAME = "rca-INC-10006-loyalty-consumer-oom.pdf"
HEADER = "ABC Technologies (fictional) - Internal - Post-incident report RCA-2026-014"
FOOTER = "Page {page} of {pages}"

PAGES = [
    PdfPage(
        [
            "Root cause analysis: Loyalty points not credited after purchase",
            "",
            "Incident: INC-10006    Priority: P2    Status: Closed",
            "Affected system: Loyalty service (loyalty-points-consumer)",
            "Environment: production",
            "Report owner: L3 support, loyalty team",
            "Contact: priya.menon@abc-tech.example, phone +1-555-0142",
            "",
            "1. Summary",
            "",
            "From 18:05 on 15 October 2026, purchases made in stores and online did",
            "not earn loyalty points. The loyalty-points-consumer, which reads",
            "purchase messages from the loyalty.purchases queue, crashed with",
            "java.lang.OutOfMemoryError: Java heap space and was not restarted,",
            "because its restart policy was set to never. Messages piled up in the",
            "queue until the night shift noticed the backlog at 04:30.",
            "",
            "2. Customer impact",
            "",
            "About 41,000 purchases had no points credited for up to eleven hours.",
            "No points were lost: every message stayed in the queue and was",
            "replayed after the fix. Customer service received 230 complaints.",
        ]
    ),
    PdfPage(
        [
            "3. Timeline (UTC)",
            "",
            "17:50  MemoryMonitor warns: heap usage 91% after full GC.",
            "18:02  Heap usage 98% (1.96 GB of 2.00 GB) after full GC.",
            "18:05  Uncaught OutOfMemoryError in consumer thread consumer-1.",
            "18:05  ConsumerSupervisor: consumer stopped; not restarting",
            "       (restart policy: never).",
            "18:10  loyalty-api reports 0 active consumers on loyalty.purchases.",
            "04:30  Night shift sees the queue depth alert and opens INC-10006.",
            "05:10  Consumer restarted with a 4 GB heap on host 10.40.2.17.",
            "06:45  Backlog replayed; points credited to all affected members.",
            "",
            "4. Root cause",
            "",
            "A promotion released that afternoon attached the full basket to every",
            "purchase message. The consumer keeps a batch of messages in memory",
            "while it calculates points, so larger messages meant a much larger",
            "heap. The 2 GB heap was enough for normal baskets but not for the",
            "promotion's. When the JVM ran out of heap the consumer stopped, and",
            "the supervisor's restart policy (never) left it down.",
        ]
    ),
    PdfPage(
        [
            "5. Contributing factors",
            "",
            "- The queue depth alert fired only above 50,000 messages.",
            "- The heap size had not been reviewed since the consumer was built.",
            "- The deployment script printed the broker credentials in the",
            "  release log: broker_password=Loyalty-Rel-2026 and api_key",
            "  tok_fake_9Qm2Lx7Rv4Kp8Zt3 (both rotated on 16 October).",
            "",
            "6. Corrective actions",
            "",
            "1. Restart policy for all queue consumers set to on-failure.",
            "2. Heap raised to 4 GB; batch size limited to 200 messages.",
            "3. Queue depth alert lowered to 5,000 messages, and an alert on",
            "   zero active consumers added.",
            "4. Secrets removed from release logs (see SOP-SEC-03).",
            "",
            "7. Lessons learned",
            "",
            "A consumer that stops quietly is worse than one that fails loudly:",
            "always alert on the number of active consumers, not only on errors.",
        ]
    ),
]


def build() -> bytes:
    return build_pdf(PAGES, header=HEADER, footer=FOOTER)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=get_settings().sample_data_dir / "documents")
    parser.add_argument("--check", action="store_true", help="only compare, don't write")
    args = parser.parse_args(argv)

    target = args.out / FILE_NAME
    content = build()
    if args.check:
        same = target.is_file() and target.read_bytes() == content
        print(f"{target}: {'up to date' if same else 'DIFFERENT, regenerate it'}")
        return 0 if same else 1
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    print(f"Wrote {target} ({len(content):,} bytes, {len(PAGES)} pages)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
