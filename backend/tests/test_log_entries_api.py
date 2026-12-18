"""Tests for browsing log entries and filter values via the API (OPS-23)."""

import json

import pytest

from tests.test_error_grouping import (
    api,  # noqa: F401  (fixture)
    create_sample_incident,
    upload_sample_logs,
)

pytestmark = pytest.mark.usefixtures("require_database")

# A small synthetic JSON-lines log: 1 line per entry, so line_no == position + 1.
ROWS = [
    ("2026-03-14T09:00:00Z", "INFO", "checkout-api", "app-01", "Service started"),
    ("2026-03-14T09:01:00Z", "WARN", "checkout-api", "app-01", "Slow response 950 ms"),
    ("2026-03-14T09:02:00Z", "ERROR", "payment-gateway", "app-02", "Timeout calling bank"),
    ("2026-03-14T09:03:00Z", "ERROR", "checkout-api", "app-02", "Discount 100% applied twice"),
    ("2026-03-14T09:04:00Z", "INFO", "payment-gateway", "app-01", "Retry succeeded"),
    ("2026-03-14T09:05:00Z", "ERROR", "payment-gateway", "app-02", "TIMEOUT calling bank"),
    ("2026-03-14T09:06:00Z", "DEBUG", "checkout-api", "app-01", "cache_hit=true"),
]
JSONL = "\n".join(
    json.dumps({"timestamp": t, "level": lv, "service": s, "host": h, "message": m})
    for t, lv, s, h, m in ROWS
)
# A text log whose 2nd entry spans lines 2-4 (a stack trace).
TEXT = (
    "2026-03-14T09:00:00Z INFO [main] com.example.App - Started\n"
    "2026-03-14T09:00:05Z ERROR [main] com.example.App - Boom\n"
    "java.lang.IllegalStateException: boom\n"
    "\tat com.example.App.run(App.java:42)\n"
    "2026-03-14T09:00:09Z INFO [main] com.example.App - Recovered\n"
)


def new_incident(api) -> int:  # noqa: F811
    response = api.post(
        "/api/incidents",
        json={
            "title": "Checkout errors (synthetic)",
            "priority": "P2",
            "affected_system": "checkout",
            "started_at": "2026-03-14T09:00:00Z",
        },
    )
    assert response.status_code == 201
    return response.json()["id"]


def upload(api, incident_id: int, name: str, content: str) -> int:  # noqa: F811
    response = api.post(
        f"/api/incidents/{incident_id}/logs",
        files={"file": (name, content.encode(), "text/plain")},
    )
    assert response.status_code == 201
    assert response.json()["status"] == "parsed"
    return response.json()["id"]


@pytest.fixture
def jsonl_file(api):  # noqa: F811
    incident_id = new_incident(api)
    return incident_id, upload(api, incident_id, "app.jsonl", JSONL)


def entries(api, incident_id: int, file_id: int, **params) -> dict:  # noqa: F811
    response = api.get(f"/api/incidents/{incident_id}/logs/{file_id}/entries", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def lines(page: dict) -> list[int]:
    return [item["line_no"] for item in page["items"]]


# --- Paging ---------------------------------------------------------------------------


def test_entries_come_in_line_order_with_a_total(api, jsonl_file):  # noqa: F811
    incident_id, file_id = jsonl_file
    page = entries(api, incident_id, file_id)
    assert page["total"] == 7
    assert lines(page) == [1, 2, 3, 4, 5, 6, 7]
    first = page["items"][0]
    assert first["evidence_id"] == f"EV-LOG-{file_id}:1"
    assert first["level"] == "INFO"
    assert first["service"] == "checkout-api"
    assert "raw" not in first


def test_limit_and_offset_page_through_the_entries(api, jsonl_file):  # noqa: F811
    incident_id, file_id = jsonl_file
    page = entries(api, incident_id, file_id, limit=3, offset=3)
    assert lines(page) == [4, 5, 6]
    assert (page["total"], page["offset"], page["limit"]) == (7, 3, 3)


# --- Filters ---------------------------------------------------------------------------


def test_level_filter_accepts_several_levels(api, jsonl_file):  # noqa: F811
    incident_id, file_id = jsonl_file
    page = entries(api, incident_id, file_id, level=["ERROR", "WARN"])
    assert lines(page) == [2, 3, 4, 6]
    assert page["total"] == 4


def test_service_and_host_filters_match_exactly(api, jsonl_file):  # noqa: F811
    incident_id, file_id = jsonl_file
    assert lines(entries(api, incident_id, file_id, service="payment-gateway")) == [3, 5, 6]
    assert lines(entries(api, incident_id, file_id, service="payment")) == []
    page = entries(api, incident_id, file_id, service="payment-gateway", host="app-02")
    assert lines(page) == [3, 6]


def test_keyword_ignores_case_and_treats_wildcards_as_text(api, jsonl_file):  # noqa: F811
    incident_id, file_id = jsonl_file
    assert lines(entries(api, incident_id, file_id, q="timeout")) == [3, 6]
    assert lines(entries(api, incident_id, file_id, q="100%")) == [4]
    # "_" is a LIKE wildcard: escaped, it only matches a real underscore.
    assert lines(entries(api, incident_id, file_id, q="cache_hit")) == [7]
    assert lines(entries(api, incident_id, file_id, q="cache-hit")) == []


def test_time_range_includes_both_ends(api, jsonl_file):  # noqa: F811
    incident_id, file_id = jsonl_file
    page = entries(
        api, incident_id, file_id, **{"from": "2026-03-14T09:02:00Z", "to": "2026-03-14T09:04:00Z"}
    )
    assert lines(page) == [3, 4, 5]
    # Without a time zone, UTC is assumed.
    assert lines(entries(api, incident_id, file_id, **{"from": "2026-03-14T09:05:00"})) == [6, 7]


def test_time_range_backwards_is_rejected(api, jsonl_file):  # noqa: F811
    incident_id, file_id = jsonl_file
    response = api.get(
        f"/api/incidents/{incident_id}/logs/{file_id}/entries",
        params={"from": "2026-03-14T10:00:00Z", "to": "2026-03-14T09:00:00Z"},
    )
    assert response.status_code == 422


@pytest.mark.parametrize(
    "params",
    [{"level": "LOUD"}, {"limit": 0}, {"limit": 501}, {"offset": -1}, {"at_line": 0}],
)
def test_invalid_parameters_are_rejected(api, jsonl_file, params):  # noqa: F811
    incident_id, file_id = jsonl_file
    response = api.get(f"/api/incidents/{incident_id}/logs/{file_id}/entries", params=params)
    assert response.status_code == 422


# --- Jumping to a line ------------------------------------------------------------------


def test_at_line_returns_the_page_containing_that_line(api, jsonl_file):  # noqa: F811
    incident_id, file_id = jsonl_file
    page = entries(api, incident_id, file_id, limit=3, at_line=5, offset=0)
    assert page["offset"] == 3
    assert lines(page) == [4, 5, 6]
    assert page["target_line_no"] == 5


def test_at_line_respects_the_filters(api, jsonl_file):  # noqa: F811
    incident_id, file_id = jsonl_file
    # Among the ERROR entries (lines 3, 4, 6), line 6 is the 3rd: page 2 with limit 2.
    page = entries(api, incident_id, file_id, level="ERROR", limit=2, at_line=6)
    assert (page["offset"], lines(page), page["target_line_no"]) == (2, [6], 6)
    # Line 5 is INFO, so it's filtered out: no target to highlight.
    page = entries(api, incident_id, file_id, level="ERROR", limit=2, at_line=5)
    assert page["target_line_no"] is None


def test_at_line_inside_a_stack_trace_targets_the_whole_entry(api):  # noqa: F811
    incident_id = new_incident(api)
    file_id = upload(api, incident_id, "app.log", TEXT)
    page = entries(api, incident_id, file_id, at_line=4)
    assert page["target_line_no"] == 2
    target = next(item for item in page["items"] if item["line_no"] == 2)
    assert target["end_line_no"] == 4
    assert "App.java:42" in target["stack_trace"]
    # The keyword search also looks inside stack traces.
    assert lines(entries(api, incident_id, file_id, q="illegalstate")) == [2]


def test_at_line_past_the_end_falls_back_to_the_offset(api, jsonl_file):  # noqa: F811
    incident_id, file_id = jsonl_file
    page = entries(api, incident_id, file_id, at_line=999, limit=3, offset=3)
    assert (page["offset"], page["target_line_no"]) == (3, None)


# --- Not found ---------------------------------------------------------------------------


def test_another_incidents_file_is_not_found(api, jsonl_file):  # noqa: F811
    _, file_id = jsonl_file
    other = new_incident(api)
    response = api.get(f"/api/incidents/{other}/logs/{file_id}/entries")
    assert response.status_code == 404


def test_facets_of_an_unknown_incident_are_not_found(api):  # noqa: F811
    assert api.get("/api/incidents/999999/logs/facets").status_code == 404


# --- Facets and evidence ------------------------------------------------------------------


def test_facets_list_services_hosts_and_time_span(api, jsonl_file):  # noqa: F811
    incident_id, _ = jsonl_file
    facets = api.get(f"/api/incidents/{incident_id}/logs/facets").json()
    assert facets["services"] == ["checkout-api", "payment-gateway"]
    assert facets["hosts"] == ["app-01", "app-02"]
    assert facets["first_timestamp"].startswith("2026-03-14T09:00:00")
    assert facets["last_timestamp"].startswith("2026-03-14T09:06:00")


def test_facets_of_an_incident_without_logs_are_empty(api):  # noqa: F811
    incident_id = new_incident(api)
    facets = api.get(f"/api/incidents/{incident_id}/logs/facets").json()
    assert facets == {"services": [], "hosts": [], "first_timestamp": None, "last_timestamp": None}


def test_error_group_samples_have_evidence_ids_that_open_in_the_viewer(api, db_session):  # noqa: F811
    incident_id = create_sample_incident(api, db_session, "INC-10001")
    upload_sample_logs(api, incident_id, "INC-10001")

    groups = api.get(f"/api/incidents/{incident_id}/error-groups").json()
    top = groups[0]
    assert len(top["sample_evidence_ids"]) == len(top["sample_entry_ids"]) > 0

    for evidence_id in top["sample_evidence_ids"]:
        file_id, line = evidence_id.removeprefix("EV-LOG-").split(":")
        page = entries(api, incident_id, int(file_id), at_line=int(line))
        assert page["target_line_no"] == int(line)
        assert evidence_id in [item["evidence_id"] for item in page["items"]]

    # The evidence lookup of a group fills them in too.
    found = api.get(f"/api/evidence/{top['evidence_id']}").json()
    assert found["error_group"]["sample_evidence_ids"] == top["sample_evidence_ids"]
