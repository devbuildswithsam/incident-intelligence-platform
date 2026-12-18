"""The evidence check (OPS-62): pure rules, no database."""

import pytest

from app.preprocessing.evidence_check import (
    ENOUGH,
    FAILED_FILES,
    NO_ERRORS,
    NO_LOGS,
    NONE,
    PENDING_FILES,
    SERVICE_WITHOUT_LOGS,
    THIN,
    EvidenceCheck,
    LogFileFact,
    check_evidence,
    mentioned_services,
    service_name,
)

PARSED = LogFileFact("payment-gateway.log", "parsed")


def check(**overrides):
    values = {
        "files": [PARSED],
        "error_messages": ["Timeout waiting for a free connection"],
        "services_with_logs": ["payment-gateway"],
        "error_groups": 3,
        "markers": 0,
        "knowledge_documents": 4,
    }
    values.update(overrides)
    return check_evidence(**values)


def kinds(result: EvidenceCheck) -> list[str]:
    return [gap.kind for gap in result.gaps]


def test_parsed_logs_with_errors_and_no_gaps_are_enough():
    result = check()
    assert result.level == ENOUGH and result.gaps == []
    assert result.summary() == (
        "Evidence: enough. 1 parsed log file(s), 3 error group(s), 0 timeline marker(s), "
        "4 knowledge document(s). No gaps found."
    )


def test_no_logs_and_no_markers_is_none():
    result = check(files=[], error_messages=[], services_with_logs=[], error_groups=0)
    assert result.level == NONE
    assert kinds(result) == [NO_LOGS]
    assert "Upload the logs of the affected services" in result.gaps[0].how_to_get


def test_markers_alone_are_something_to_analyse():
    result = check(files=[], error_messages=[], services_with_logs=[], error_groups=0, markers=1)
    assert result.level == THIN and kinds(result) == [NO_LOGS]


def test_the_affected_system_is_named_in_the_advice():
    result = check(files=[], error_messages=[], error_groups=0, affected_system="Retail POS")
    assert "Upload the logs of Retail POS" in result.gaps[0].how_to_get


def test_files_still_parsing_and_unreadable_files_are_gaps():
    files = [PARSED, LogFileFact("big.jsonl", "uploaded"), LogFileFact("x.bin", "failed")]
    result = check(files=files)
    assert result.level == THIN
    assert kinds(result) == [PENDING_FILES, FAILED_FILES]
    assert result.pending_files == ["big.jsonl"] and result.failed_files == ["x.bin"]
    assert "big.jsonl" in result.gaps[0].description


def test_only_unparsed_files_is_none():
    result = check(files=[LogFileFact("big.jsonl", "uploaded")], error_messages=[], error_groups=0)
    assert result.level == NONE
    assert kinds(result) == [NO_LOGS, PENDING_FILES]
    assert result.gaps[0].description == "None of the uploaded log files is parsed yet."


def test_logs_without_any_warning_or_error_are_thin():
    result = check(error_messages=[], error_groups=0)
    assert result.level == THIN and kinds(result) == [NO_ERRORS]


def test_an_upstream_without_logs_is_a_gap():
    """Scenario 16: the proxy blames order-api, whose logs weren't uploaded."""
    line = (
        "upstream order-api prematurely closed connection while reading response header "
        "(request /api/v1/orders/843148), returned 502"
    )
    result = check(
        files=[LogFileFact("edge-proxy.log", "parsed")],
        error_messages=[line] * 12,
        services_with_logs=[],
    )
    assert result.level == THIN
    assert kinds(result) == [SERVICE_WITHOUT_LOGS]
    gap = result.gaps[0]
    assert gap.description == (
        "No logs from order-api, which 12 warning/error line(s) name as the upstream."
    )
    assert "metrics" in gap.how_to_get and "deployments" in gap.how_to_get


def test_a_called_service_without_logs_is_a_gap():
    result = check(error_messages=["Call to pricing-service took 2300 ms (threshold 500 ms)"])
    assert [g.description for g in result.gaps] == [
        "No logs from pricing-service, which 1 warning/error line(s) name as the called service."
    ]


def test_a_service_with_its_own_logs_is_not_a_gap():
    lines = ["upstream payment-gateway timed out", "call to payment-gateway.internal:8443 failed"]
    assert check(error_messages=lines).gaps == []
    # Matched by the log file's name when entries have no service field.
    result = check(
        files=[PARSED, LogFileFact("pricing-service.jsonl", "parsed")],
        error_messages=["Call to pricing-service took 2300 ms"],
        services_with_logs=[],
    )
    assert result.gaps == []


@pytest.mark.parametrize(
    "line",
    [
        "upstream server closed the connection",  # a plain word, not a service name
        "call to 10.0.4.12 failed",  # an IP address
        "request to /api/v1/orders failed",  # a path
        "Payment declined by issuer",
    ],
)
def test_plain_words_ips_and_paths_are_not_services(line):
    assert check(error_messages=[line]).gaps == []


def test_service_names_are_normalised():
    assert service_name("order-api:8080") == "order-api"
    assert service_name("Order-API.internal") == "order-api"
    assert service_name("checkout-api.svc.cluster") == "checkout-api"  # suffixes in any order
    # Kubernetes service address: the service is the first label.
    assert service_name("inventory-api.staging.svc.cluster.local") == "inventory-api"
    # A bare word without - _ or . is too ambiguous to call a service (conservative).
    assert service_name("auth.svc.cluster") is None
    assert service_name("db") is None
    assert service_name("10.0.0.1") is None


def test_each_line_counts_a_service_once_and_gaps_are_capped():
    counts = mentioned_services(["upstream a-api: call to a-api failed"])
    assert counts[("a-api", "upstream")] == 1 and ("a-api", "called service") not in counts

    lines = [f"upstream svc-{i} refused" for i in range(9)]
    result = check(error_messages=lines)
    assert kinds(result) == [SERVICE_WITHOUT_LOGS] * 5


def test_round_trip_as_json():
    result = check(files=[PARSED, LogFileFact("x.bin", "failed")])
    assert EvidenceCheck.from_json(result.to_json()) == result
