"""Without a known rule, findings name where the failure started."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from logopsy.correlate import derive_findings
from logopsy.models import LogLevel, LogRecord, LogSearchResult, TimeWindow

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def rec(second, service, message, level=LogLevel.ERROR):
    return LogRecord(timestamp=T0 + timedelta(seconds=second), service=service, level=level, message=message)


def result(records, **kw):
    r = LogSearchResult.from_records(source="s", query="", window=TimeWindow.last(), records=records)
    return r.model_copy(update=kw)


def test_names_the_earliest_failing_service_and_its_message():
    errors = [rec(1, "payment", "card declined\x1b[2J"), rec(2, "frontend", "order failed")]
    findings = derive_findings(errors, status=500)
    assert findings == ["First error came from **payment**: card declined [2J"]


def test_known_rule_stays_first():
    findings = derive_findings([rec(1, "gateway", "x-ibm-client-id=[]")], status=None)
    assert "IBM API Gateway" in findings[0] and "**gateway**" in findings[1]


def test_first_error_survives_a_newest_first_flood():
    flood = [rec(100 - i, "frontend", f"e{i}") for i in range(50)] + [rec(0, "payment", "origin")]
    assert result(flood).errors[0].service == "payment"


def test_truncated_logs_say_the_start_may_be_missing():
    r = result([rec(1, "frontend", "x")], truncated=True)
    findings = derive_findings(r.errors, status=None, per_source=[r])
    assert "**frontend**" in findings[0] and "older" in findings[1]


def test_logs_without_errors_are_not_called_a_bad_id():
    r = result([rec(1, "frontend", "ok", LogLevel.INFO)])
    finding = derive_findings([], status=None, per_source=[r])[0]
    assert "1 log line" in finding and "check the id" not in finding
