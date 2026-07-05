"""Shared fixtures: a FakeLogSource that proves the generic adapter seam.

If logopsy's core can correlate over this fake without importing Datadog, then
adding Loki/ELK/CloudWatch is purely an adapter exercise.
"""

from __future__ import annotations

import pytest

from logopsy.models import (
    LogLevel,
    LogQuery,
    LogRecord,
    LogSearchResult,
    SourceCapabilities,
)
from logopsy.sources.base import LogSource, SourceRegistry


class FakeLogSource(LogSource):
    name = "fake"

    def __init__(self, records: list[LogRecord], *, configured: bool = True) -> None:
        self._records = records
        self._configured = configured
        self.calls: list[LogQuery] = []

    def capabilities(self) -> SourceCapabilities:
        return SourceCapabilities(
            name=self.name,
            supports_tx_id=True,
            configured=self._configured,
            detail=None if self._configured else "fake not configured",
        )

    async def search(self, query: LogQuery) -> LogSearchResult:
        self.calls.append(query)
        if not self._configured:
            return LogSearchResult(
                source=self.name, query="", window=query.window, error="fake not configured"
            )
        wanted = query.trace_id or query.tx_id
        matched = [
            r for r in self._records if wanted in (r.trace_id, r.tx_id)
        ] if wanted else list(self._records)
        return LogSearchResult.from_records(
            source=self.name,
            query=str(wanted or "all"),
            window=query.window,
            records=matched,
            deep_link="https://fake.example/logs",
        )


@pytest.fixture
def sample_records() -> list[LogRecord]:
    return [
        LogRecord(
            service="service-orders",
            level=LogLevel.INFO,
            message="orchestrating approve-merge",
            trace_id="TRACE1",
            tx_id="TX1",
        ),
        LogRecord(
            service="service-payments",
            level=LogLevel.ERROR,
            message=(
                "Upstream Error: status - 403 ... error headers from upstream: "
                "{x-ibm-client-id=[] x-global-transaction-id=[TX1] user_id=[42]}"
            ),
            trace_id="TRACE1",
            tx_id="TX1",
        ),
    ]


@pytest.fixture
def registry_with_fake(sample_records) -> tuple[SourceRegistry, FakeLogSource]:
    reg = SourceRegistry()
    fake = FakeLogSource(sample_records)
    reg.register(fake)
    return reg, fake
