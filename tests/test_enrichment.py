"""Enrichment looks where the failure happened, and never reads an outage as "no errors"."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import pytest

from logopsy import cli, service
from logopsy.correlate import correlate
from logopsy.models import LogSearchResult, SourceCapabilities
from logopsy.sources.base import LogSource, SourceRegistry


class BrokenSource(LogSource):
    name = "broken"

    def capabilities(self):
        return SourceCapabilities(name=self.name, configured=True)

    async def search(self, query):
        return LogSearchResult(source=self.name, query="", window=query.window, error="HTTP 403")


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


def write_report(path, captured, **extra):
    tests = [{"capturedAt": c} for c in captured]
    report = {"generatedAt": "2026-06-28T08:30:00Z", "clusterCount": 1,
              "clusters": [{"txId": "TX1", "tests": tests}], **extra}
    (path / "last-autopsy.json").write_text(json.dumps(report))


@pytest.mark.parametrize("captured,extra,start,end", [
    (["2026-06-28T07:56:00Z"], {}, utc(2026, 6, 28, 7, 41), utc(2026, 6, 28, 7, 58)),
    # one cluster, many tests: cover all of them
    (["2026-06-28T08:10:00Z", "2026-06-28T07:56:00"], {}, utc(2026, 6, 28, 7, 41), utc(2026, 6, 28, 8, 12)),
    # no usable capture time: the whole run, ending at the report
    ([None, "garbage"], {"sinceMinutes": 60}, utc(2026, 6, 28, 7, 30), utc(2026, 6, 28, 8, 32)),
])
def test_enrich_searches_around_the_failure(tmp_path, registry_with_fake, captured, extra, start, end):
    reg, fake = registry_with_fake
    write_report(tmp_path, captured, **extra)
    asyncio.run(service.autopsy_summary(reg, autopsy_dir=tmp_path, enrich=True))
    cli._enrich_clusters(reg, service.load_autopsy(tmp_path), 15)  # --dashboard path
    assert [(q.window.start, q.window.end) for q in fake.calls] == [(start, end)] * 2


async def test_failed_source_is_not_reported_as_no_errors(tmp_path):
    reg = SourceRegistry()
    reg.register(BrokenSource())
    write_report(tmp_path, ["2026-06-28T07:56:00Z"])
    summary = await service.autopsy_summary(reg, autopsy_dir=tmp_path, enrich=True)
    for findings in (summary["clusters"][0]["findings"], (await correlate(reg, tx_id="TX1")).findings):
        text = " ".join(findings)
        assert "broken" in text and "HTTP 403" in text
        assert "No error-level logs" not in text


async def test_partial_failure_keeps_the_cause_and_flags_the_gap(registry_with_fake):
    reg, _ = registry_with_fake
    reg.register(BrokenSource())
    findings = (await correlate(reg, tx_id="TX1")).findings
    assert "IBM API Gateway" in findings[0]
    assert "broken" in findings[-1]


async def test_no_configured_source_says_so():
    findings = (await correlate(SourceRegistry(), tx_id="TX1")).findings
    assert findings == ["No log source is configured, so nothing was searched. Run `logopsy sources`."]
