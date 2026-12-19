#!/usr/bin/env bash
# Create an incident, upload a log, run an investigation and print the cited report.
#
# Needs bash, curl and jq. With Incident Intelligence running (Docker Compose):
#
#   export INCIDENT_INTEL_TOKEN=opk_...      # Account page, My API tokens (engineer or admin)
#   ./investigate.sh                   # or: INCIDENT_INTEL_URL=http://localhost:8000 ./investigate.sh
#   LOG=./my.log TITLE="Checkout errors" ./investigate.sh
#
# Everything it sends is sample data (a fictional incident, a synthetic log).
set -euo pipefail

URL="${INCIDENT_INTEL_URL:-http://localhost:8080}"
URL="${URL%/}"
HERE="$(cd "$(dirname "$0")" && pwd)"
LOG="${LOG:-$HERE/sample.log}"
TITLE="${TITLE:-Checkout API returning 503 errors (example)}"
SYSTEM="${SYSTEM:-checkout-api}"
STARTED_AT="${STARTED_AT:-2026-11-03T01:00:40Z}"
TIMEOUT="${TIMEOUT:-180}"

if [ -z "${INCIDENT_INTEL_TOKEN:-}" ]; then
  echo "Set INCIDENT_INTEL_TOKEN to a personal API token (Account page, My API tokens)." >&2
  exit 2
fi
command -v jq >/dev/null || { echo "This example needs jq: https://jqlang.org/download/" >&2; exit 2; }

# api METHOD PATH [curl options...]: prints the JSON answer, stops on an HTTP error.
api() {
  local method="$1" path="$2"
  shift 2
  curl --silent --show-error --fail-with-body -X "$method" \
    -H "Authorization: Bearer $INCIDENT_INTEL_TOKEN" "$@" "$URL$path"
}
post_json() { api POST "$1" -H "Content-Type: application/json" --data "$2"; }

# wait_for WHAT COMMAND...: runs COMMAND every second until it prints something.
wait_for() {
  local what="$1" result
  shift
  for _ in $(seq "$TIMEOUT"); do
    result="$("$@")"
    if [ -n "$result" ]; then printf '%s' "$result"; return; fi
    sleep 1
  done
  echo "Timed out after $TIMEOUT s waiting for $what." >&2
  exit 1
}

echo "Incident Intelligence $(api GET /api/health | jq -r .version) at $URL"

# 1. Create the incident. Times need a time zone ("Z" is UTC). jq builds the
#    JSON, so quotes in the title can't break it.
incident="$(post_json /api/incidents "$(jq -n \
  --arg title "$TITLE" --arg system "$SYSTEM" --arg started "$STARTED_AT" \
  '{title: $title, description: "Customers see intermittent 503 errors at checkout. (fictional)",
    priority: "P2", category: "application", affected_system: $system, started_at: $started}')")"
incident_id="$(jq -r .id <<<"$incident")"
echo "Created $(jq -r .external_ref <<<"$incident") (id $incident_id)"

# 2. Upload the log (multipart form field "file"); the worker parses it.
log_id="$(api POST "/api/incidents/$incident_id/logs" -F "file=@$LOG" | jq -r .id)"
echo "Uploaded $(basename "$LOG") (log file $log_id), waiting for it to be parsed..."
log_parsed() {
  api GET "/api/incidents/$incident_id/logs" | jq -c --argjson id "$log_id" \
    '.[] | select(.id == $id and .status != "uploaded")'
}
log_file="$(wait_for "the log to be parsed" log_parsed)"
if [ "$(jq -r .status <<<"$log_file")" != "parsed" ]; then
  echo "Parsing failed: $(jq -r .parse_error <<<"$log_file")" >&2
  exit 1
fi
echo "Parsed: $(jq -r '"\(.entry_count) entries, format \(.format)"' <<<"$log_file")"

# 3. Investigate, and follow it until it has a report.
investigation_id="$(post_json "/api/incidents/$incident_id/investigations" '{}' | jq -r .id)"
echo "Investigation $investigation_id started"
investigation_done() {
  local current status
  current="$(api GET "/api/investigations/$investigation_id")"
  status="$(jq -r .status <<<"$current")"
  if [ "$status" = "waiting" ]; then
    # It asks about missing evidence; this example has no more logs.
    echo "  It asks about missing evidence -> continuing without" >&2
    post_json "/api/investigations/$investigation_id/answer" '{"option": "continue"}' >/dev/null
  elif [ "$status" = "succeeded" ] || [ "$status" = "failed" ]; then
    printf '%s' "$current"
  fi
}
investigation="$(wait_for "the investigation" investigation_done)"
jq -r '.steps[] | "  \(.status | . + " " * (9 - length)) \(.name)"' <<<"$investigation"
if [ "$(jq -r .status <<<"$investigation")" != "succeeded" ]; then
  echo "The investigation failed: $(jq -r .error <<<"$investigation")" >&2
  exit 1
fi

jq -r '.report as $r | $r.content as $c |
  "\nModel: \($r.provider) / \($r.model)  (prompt \($r.prompt_version))",
  (if $r.citation_check then "Citations: \($r.citation_check.valid_citations) of \($r.citation_check.total_citations) valid" else empty end),
  "\nSummary\n  \($c.summary)",
  (if ($c.findings | length) > 0 then "\nFindings", ($c.findings[] | "  - \(.statement)  [\(.evidence_ids | join(", "))]") else empty end),
  (if ($c.suspected_causes | length) > 0 then "\nSuspected causes (an engineer confirms or rejects them)",
     ($c.suspected_causes[] | "  - \(.title) (\(.status), confidence \(.confidence))\n    \(.explanation)  [\(.evidence_ids | join(", "))]") else empty end),
  (if ($c.recommended_checks | length) > 0 then "\nRecommended checks", ($c.recommended_checks[] | "  - \(.action)  [\(.evidence_ids | join(", "))]") else empty end)
' <<<"$investigation"
echo
echo "Open it: $URL/incidents/$incident_id?tab=investigations"
