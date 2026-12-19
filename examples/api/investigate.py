"""Create an incident, upload a log, run an investigation and print the cited report.

Python 3.10+, standard library only. With Incident Intelligence running (Docker Compose):

    INCIDENT_INTEL_TOKEN=opk_...  python investigate.py
    INCIDENT_INTEL_TOKEN=opk_...  python investigate.py --log my.log --title "Checkout errors"

The token is a personal API token of an engineer or admin (Account page, My
API tokens). INCIDENT_INTEL_URL defaults to http://localhost:8080 (the app, through
nginx); http://localhost:8000 (the backend directly) works too.

Everything it sends is sample data: a fictional incident and a small synthetic
log, unless you pass your own --log.
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
SAMPLE_LOG = HERE / "sample.log"


class Api:
    def __init__(self, base_url: str, token: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}

    def call(self, method: str, path: str, body: bytes | None = None, content_type: str = ""):
        headers = dict(self.headers)
        if content_type:
            headers["Content-Type"] = content_type
        request = urllib.request.Request(
            self.base_url + path, data=body, method=method, headers=headers
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read() or b"null")
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:500]
            raise SystemExit(f"{method} {path} -> HTTP {error.code}: {detail}") from None
        except urllib.error.URLError as error:
            raise SystemExit(f"Can't reach {self.base_url}: {error.reason}") from None

    def get(self, path: str):
        return self.call("GET", path)

    def post_json(self, path: str, data: dict | None = None):
        return self.call("POST", path, json.dumps(data or {}).encode(), "application/json")

    def upload(self, path: str, filename: str, content: bytes):
        """POST a file as multipart/form-data, field name `file`."""
        boundary = uuid.uuid4().hex
        body = (
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                "Content-Type: application/octet-stream\r\n\r\n"
            ).encode()
            + content
            + f"\r\n--{boundary}--\r\n".encode()
        )
        return self.call("POST", path, body, f"multipart/form-data; boundary={boundary}")


def wait_for(check, what: str, timeout: float):
    """Call `check()` every second until it returns something, or give up."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(1)
    raise SystemExit(f"Timed out after {timeout:.0f} s waiting for {what}.")


def print_report(investigation: dict) -> None:
    report = investigation["report"]
    content = report["content"]
    check = report.get("citation_check") or {}
    print(f"\nModel: {report['provider']} / {report['model']}  (prompt {report['prompt_version']})")
    if check:
        print(f"Citations: {check['valid_citations']} of {check['total_citations']} valid")
    print(f"\nSummary\n  {content['summary']}")
    if content["findings"]:
        print("\nFindings")
        for finding in content["findings"]:
            print(f"  - {finding['statement']}  [{', '.join(finding['evidence_ids'])}]")
    if content["suspected_causes"]:
        print("\nSuspected causes (an engineer confirms or rejects them)")
        for cause in content["suspected_causes"]:
            print(f"  - {cause['title']} ({cause['status']}, confidence {cause['confidence']})")
            print(f"    {cause['explanation']}  [{', '.join(cause['evidence_ids'])}]")
    if content["recommended_checks"]:
        print("\nRecommended checks")
        for item in content["recommended_checks"]:
            print(f"  - {item['action']}  [{', '.join(item['evidence_ids'])}]")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--url", default=os.environ.get("INCIDENT_INTEL_URL", "http://localhost:8080"))
    parser.add_argument("--log", type=Path, default=SAMPLE_LOG, help="the log file to upload")
    parser.add_argument("--title", default="Checkout API returning 503 errors (example)")
    parser.add_argument("--system", default="checkout-api", help="the affected system")
    parser.add_argument(
        "--started-at",
        default="2026-11-03T01:00:40Z",
        help="when the incident started, with a time zone (the sample log's spike)",
    )
    parser.add_argument("--timeout", type=float, default=180, help="seconds to wait for each stage")
    args = parser.parse_args(argv)

    token = os.environ.get("INCIDENT_INTEL_TOKEN", "")
    if not token:
        print("Set INCIDENT_INTEL_TOKEN to a personal API token (Account page, My API tokens).")
        return 2
    api = Api(args.url, token)

    print(f"Incident Intelligence {api.get('/api/health')['version']} at {api.base_url}")

    # 1. Create the incident. Times need a time zone ("Z" is UTC).
    incident = api.post_json(
        "/api/incidents",
        {
            "title": args.title,
            "description": "Customers see intermittent 503 errors at checkout. (fictional)",
            "priority": "P2",
            "category": "application",
            "affected_system": args.system,
            "started_at": args.started_at,
        },
    )
    print(f"Created {incident['external_ref']} (id {incident['id']})")

    # 2. Upload the log. The worker parses it in the background.
    log_file = api.upload(
        f"/api/incidents/{incident['id']}/logs", args.log.name, args.log.read_bytes()
    )
    print(f"Uploaded {args.log.name} (log file {log_file['id']}), waiting for it to be parsed...")

    def parsed():
        files = api.get(f"/api/incidents/{incident['id']}/logs")
        mine = next(f for f in files if f["id"] == log_file["id"])
        return mine if mine["status"] != "uploaded" else None

    log_file = wait_for(parsed, "the log to be parsed", args.timeout)
    if log_file["status"] != "parsed":
        raise SystemExit(f"Parsing failed: {log_file.get('parse_error')}")
    print(f"Parsed: {log_file['entry_count']} entries, format {log_file['format']}")

    # 3. Investigate, and follow it until it has a report.
    investigation = api.post_json(f"/api/incidents/{incident['id']}/investigations")
    print(f"Investigation {investigation['id']} started")

    def finished():
        current = api.get(f"/api/investigations/{investigation['id']}")
        if current["status"] == "waiting":
            # It asks about missing evidence (for example the logs of another
            # service). This example has no more logs, so it continues without.
            question = current.get("question") or {}
            print(f"  It asks: {question.get('question', 'more evidence?')} -> continuing without")
            api.post_json(
                f"/api/investigations/{investigation['id']}/answer", {"option": "continue"}
            )
            return None
        return current if current["status"] in ("succeeded", "failed") else None

    investigation = wait_for(finished, "the investigation", args.timeout)
    for step in investigation["steps"]:
        print(f"  {step['status']:<9} {step['name']}")
    if investigation["status"] != "succeeded":
        raise SystemExit(f"The investigation failed: {investigation.get('error')}")

    print_report(investigation)
    print(f"\nOpen it: {api.base_url}/incidents/{incident['id']}?tab=investigations")
    return 0


if __name__ == "__main__":
    sys.exit(main())
