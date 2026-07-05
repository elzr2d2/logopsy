"""Core tests: models rollup, correlation over a fake source, Datadog query mapping."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from logopsy.correlate import correlate, derive_findings
from logopsy.models import LogLevel, LogQuery, LogRecord, LogSearchResult, TimeWindow
from logopsy.sources.datadog import DatadogLogSource, parse_error_headers


def test_timewindow_around_skews_forward():
    at = datetime(2026, 6, 28, 7, 56, 37, tzinfo=timezone.utc)
    w = TimeWindow.around(at, minutes=15)
    assert w.start < at < w.end
    assert (w.end - at).total_seconds() == 120  # +2 min skew


def test_search_result_rollup_counts_levels_and_extracts_ids(sample_records):
    res = LogSearchResult.from_records(
        source="x", query="q", window=TimeWindow.last(), records=sample_records
    )
    assert res.total == 2
    assert res.levels["error"] == 1
    assert res.levels["info"] == 1
    assert res.tx_ids == ["TX1"]
    assert len(res.errors) == 1


def test_parse_error_headers_finds_empty_ibm_client_id():
    msg = "blah error headers from upstream: {x-ibm-client-id=[] x-global-transaction-id=[TX1]}"
    headers = parse_error_headers(msg)
    assert headers is not None
    assert headers["x-ibm-client-id"] == ""
    assert headers["x-global-transaction-id"] == "TX1"


def test_derive_findings_flags_ibm_creds_gap():
    err = LogRecord(level=LogLevel.ERROR, message="x-ibm-client-id=[] something")
    findings = derive_findings([err], status=403)
    assert any("IBM API Gateway creds missing" in f for f in findings)


def test_derive_findings_auth_leak_500():
    err = LogRecord(level=LogLevel.ERROR, message="code=Unauthorized in body")
    findings = derive_findings([err], status=500)
    assert any("leaking as a server error" in f for f in findings)


def test_datadog_build_query_tx_and_trace():
    dd = DatadogLogSource(api_key="k", app_key="a")
    assert "x-global-transaction-id:TX9" in dd.build_query(LogQuery(tx_id="TX9"))
    assert dd.build_query(LogQuery(trace_id="T9")) == "trace_id:T9"
    assert dd.build_query(LogQuery(raw="service:foo")) == "service:foo"


def test_datadog_not_configured_returns_error_not_raise():
    dd = DatadogLogSource(api_key=None, app_key=None)
    caps = dd.capabilities()
    assert caps.configured is False


@pytest.mark.asyncio
async def test_correlate_over_fake_source(registry_with_fake):
    reg, fake = registry_with_fake
    result = await correlate(reg, tx_id="TX1", window=TimeWindow.last())
    assert result.correlation_id == "TX1"
    assert result.id_kind == "tx_id"
    assert "service-payments" in result.merged_services
    assert any("IBM API Gateway creds missing" in f for f in result.findings)
    assert len(fake.calls) == 1  # adapter was actually invoked


@pytest.mark.asyncio
async def test_correlate_skips_unconfigured_sources(sample_records):
    from logopsy.sources.base import SourceRegistry
    from tests.conftest import FakeLogSource

    reg = SourceRegistry()
    reg.register(FakeLogSource(sample_records, configured=False))
    result = await correlate(reg, tx_id="TX1", window=TimeWindow.last())
    # No configured source -> no per-source results, but no crash.
    assert result.per_source == []
    assert result.findings  # still produces a "no logs" finding


@pytest.mark.asyncio
async def test_datadog_search_maps_native_response(monkeypatch):
    dd = DatadogLogSource(api_key="k", app_key="a")

    async def fake_post(url, body, headers):
        return {
            "data": [
                {
                    "attributes": {
                        "timestamp": "2026-06-28T07:56:37.234Z",
                        "service": "service-payments",
                        "status": "error",
                        "message": "Upstream Error: status - 403 ... "
                        "error headers from upstream: {x-ibm-client-id=[] x-global-transaction-id=[TX1]}",
                        "host": "i-0123456789abcdef0",
                    }
                }
            ]
        }

    monkeypatch.setattr(dd, "_post", fake_post)
    res = await dd.search(LogQuery(trace_id="1234567890123456789", window=TimeWindow.last()))
    assert res.total == 1
    rec = res.records[0]
    assert rec.level == LogLevel.ERROR
    assert rec.tx_id == "TX1"
    assert rec.attributes["error_headers"]["x-ibm-client-id"] == ""
