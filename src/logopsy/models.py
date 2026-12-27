"""Source-agnostic data models shared by the CLI, the MCP server, and every adapter.

These are the normalized shapes. Each ``LogSource`` adapter is responsible for
mapping its backend's native response into ``LogRecord`` / ``LogSearchResult`` so
that everything above the adapter line (correlation, classification, reporting)
never has to know which backend produced the data.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]+")


def clean_text(text: str) -> str:
    """Make remote or config text safe to print: no control codes, no lone surrogates."""
    return _CONTROL.sub(" ", text.encode("utf-8", "replace").decode()).strip()


class LogLevel(str, Enum):
    """Normalized severity. Adapters map their native levels onto this set."""

    DEBUG = "debug"
    INFO = "info"
    WARN = "warn"
    ERROR = "error"
    CRITICAL = "critical"

    @classmethod
    def coerce(cls, value: str | None) -> "LogLevel":
        if not value:
            return cls.INFO
        v = value.strip().lower()
        aliases = {
            "warning": cls.WARN,
            "err": cls.ERROR,
            "fatal": cls.CRITICAL,
            "emergency": cls.CRITICAL,
        }
        if v in aliases:
            return aliases[v]
        try:
            return cls(v)
        except ValueError:
            return cls.INFO


class TimeWindow(BaseModel):
    """An inclusive [from, to] time range. Build it around an event with ``around``."""

    start: datetime
    end: datetime

    @classmethod
    def around(cls, at: datetime, minutes: int = 15) -> "TimeWindow":
        """Window anchored on an event timestamp.

        Mirrors the autopsy spine's ``--at`` behaviour: skew slightly forward so a
        log emitted a beat after the captured error is still inside the window.
        """
        half = timedelta(minutes=minutes)
        return cls(start=at - half, end=at + timedelta(minutes=2))

    @classmethod
    def last(cls, minutes: int = 15) -> "TimeWindow":
        end = _utcnow()
        return cls(start=end - timedelta(minutes=minutes), end=end)


class LogQuery(BaseModel):
    """A backend-agnostic query.

    Adapters translate the *structured* fields (``trace_id``, ``tx_id``,
    ``level``, ``service``) into their own syntax. ``raw`` is an escape hatch:
    when set, the adapter should pass it through verbatim to the backend.
    """

    text: str | None = None
    trace_id: str | None = None
    tx_id: str | None = None
    service: str | None = None
    level: LogLevel | None = None
    raw: str | None = None
    window: TimeWindow = Field(default_factory=lambda: TimeWindow.last(15))
    limit: int = 100

    def is_empty(self) -> bool:
        return not any([self.text, self.trace_id, self.tx_id, self.service, self.raw])


class LogRecord(BaseModel):
    """One normalized log line. ``attributes`` keeps the raw backend payload."""

    timestamp: datetime | None = None
    service: str = "unknown"
    level: LogLevel = LogLevel.INFO
    message: str = ""
    host: str | None = None
    trace_id: str | None = None
    tx_id: str | None = None
    source: str = "unknown"  # which adapter produced this record
    attributes: dict[str, Any] = Field(default_factory=dict)


class SourceCapabilities(BaseModel):
    """What an adapter can actually do — lets callers degrade gracefully instead
    of assuming every backend supports trace correlation or a deep-link UI."""

    name: str
    supports_trace_id: bool = True
    supports_tx_id: bool = False
    supports_raw_query: bool = True
    configured: bool = False  # credentials present and usable
    detail: str | None = None  # e.g. why it is not configured


class LogSearchResult(BaseModel):
    """A normalized search result plus a rollup, mirroring datadog-query.js summarize()."""

    source: str
    query: str
    window: TimeWindow
    total: int = 0
    records: list[LogRecord] = Field(default_factory=list)
    services: dict[str, int] = Field(default_factory=dict)
    levels: dict[str, int] = Field(default_factory=dict)
    trace_ids: list[str] = Field(default_factory=list)
    tx_ids: list[str] = Field(default_factory=list)
    errors: list[LogRecord] = Field(default_factory=list)
    deep_link: str | None = None
    error: str | None = None  # adapter-level failure (auth, timeout, ...)
    truncated: bool = False  # backend had more records than were returned

    @classmethod
    def from_records(
        cls,
        *,
        source: str,
        query: str,
        window: TimeWindow,
        records: list[LogRecord],
        deep_link: str | None = None,
    ) -> "LogSearchResult":
        """Roll a flat record list up into the summary shape. Pure; no I/O."""
        services: dict[str, int] = {}
        levels: dict[str, int] = {}
        trace_ids: set[str] = set()
        tx_ids: set[str] = set()
        errors: list[LogRecord] = []
        for r in records:
            services[r.service] = services.get(r.service, 0) + 1
            levels[r.level.value] = levels.get(r.level.value, 0) + 1
            if r.trace_id:
                trace_ids.add(r.trace_id)
            if r.tx_id:
                tx_ids.add(r.tx_id)
            if r.level in (LogLevel.ERROR, LogLevel.CRITICAL):
                errors.append(r)
        errors.sort(key=lambda r: (r.timestamp is None, r.timestamp))
        return cls(
            source=source,
            query=query,
            window=window,
            total=len(records),
            records=records,
            services=services,
            levels=levels,
            trace_ids=sorted(trace_ids),
            tx_ids=sorted(tx_ids),
            errors=errors[:20],  # oldest first: the cap must not drop where it started
            deep_link=deep_link,
        )


# ── Autopsy artifacts (mirrors .claude/autopsy/last-autopsy.json) ─────────────


class AutopsyTest(BaseModel):
    test: str | None = None
    dir: str | None = None
    capturedAt: str | None = None
    body: str | None = None


class AutopsyCluster(BaseModel):
    """One clustered HTTP failure, as written by the Node autopsy spine."""

    key: str | None = None
    tx_id: str | None = Field(default=None, alias="txId")
    trace_id: str | None = Field(default=None, alias="traceId")
    method: str | None = None
    status: int | None = None
    url: str | None = None
    tests: list[AutopsyTest] = Field(default_factory=list)

    model_config = {"populate_by_name": True}

    @property
    def correlation_id(self) -> str | None:
        """Preferred id for cross-source correlation: tx-id, else trace-id."""
        return self.tx_id or self.trace_id


def _parse_iso(value: str | None) -> datetime | None:
    """ISO timestamp as aware UTC-comparable datetime; None if absent or malformed."""
    try:
        at = datetime.fromisoformat((value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    if not 2000 <= at.year < 9999:  # zero values such as 0001-01-01 overflow when padded
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


class AutopsyReport(BaseModel):
    generatedAt: str | None = None
    sinceMinutes: int | None = None
    runDirsScanned: int | None = None
    clusterCount: int = 0
    datadogQueried: bool = False
    clusters: list[AutopsyCluster] = Field(default_factory=list)

    def window_for(self, cluster: AutopsyCluster, minutes: int = 15) -> TimeWindow:
        """When ``cluster`` failed, padded like ``TimeWindow.around``.

        Without capture times, falls back to the whole run, then to "just now".
        """
        times = [t for test in cluster.tests if (t := _parse_iso(test.capturedAt))]
        if times:
            return TimeWindow(
                start=TimeWindow.around(min(times), minutes).start,
                end=TimeWindow.around(max(times), minutes).end,
            )
        if generated := _parse_iso(self.generatedAt):
            return TimeWindow.around(generated, max(minutes, self.sinceMinutes or 0))
        return TimeWindow.last(minutes)


class CorrelationResult(BaseModel):
    """Output of correlating one id across all registered sources."""

    correlation_id: str
    id_kind: str  # "trace_id" | "tx_id"
    window: TimeWindow
    per_source: list[LogSearchResult] = Field(default_factory=list)
    merged_services: dict[str, int] = Field(default_factory=dict)
    merged_errors: list[LogRecord] = Field(default_factory=list)
    findings: list[str] = Field(default_factory=list)
