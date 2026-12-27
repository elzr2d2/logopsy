"""Datadog Logs adapter — the first concrete LogSource.

Ports the logic of the Node ``.claude/hooks/datadog-query.js`` (Logs Search API
v2, the tx/trace query builders, and the ``summarize`` rollup including the
upstream "error headers from upstream" goldmine line) onto the generic
``LogSource`` interface.

Env:
    DD_API_KEY   Datadog API key (required to be "configured")
    DD_APP_KEY   Datadog Application key (required)
    DD_SITE      Datadog site domain, default datadoghq.com
"""

from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from typing import Any

import httpx

from logopsy.models import (
    LogLevel,
    LogQuery,
    LogRecord,
    LogSearchResult,
    SourceCapabilities,
)
from logopsy.sources.base import LogSource

_ERROR_HEADERS_RE = re.compile(r"error headers from upstream:\s*\{([^}]+)\}", re.IGNORECASE)
_PAIR_RE = re.compile(r"([\w.\-]+)=\[([^\]]*)\]")


def parse_error_headers(message: str | None) -> dict[str, str] | None:
    """Extract the ``error headers from upstream: { k=[v] ... }`` map.

    This is the root-cause goldmine line referenced throughout the autopsy
    skill — it carries ``x-ibm-client-id`` (empty ``[]`` == our config gap),
    ``x-global-transaction-id``, ``user_id``, etc.
    """
    if not message:
        return None
    m = _ERROR_HEADERS_RE.search(message)
    if not m:
        return None
    return {k.lower(): v for k, v in _PAIR_RE.findall(m.group(1))}


class DatadogLogSource(LogSource):
    name = "datadog"

    def __init__(
        self,
        api_key: str | None = None,
        app_key: str | None = None,
        site: str | None = None,
        *,
        client: httpx.AsyncClient | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("DD_API_KEY")
        self.app_key = app_key if app_key is not None else os.getenv("DD_APP_KEY")
        self.site = site or os.getenv("DD_SITE") or "datadoghq.com"
        self._client = client
        self._timeout = timeout

    # ── Capability declaration ────────────────────────────────────────────────

    def capabilities(self) -> SourceCapabilities:
        configured = bool(self.api_key and self.app_key)
        return SourceCapabilities(
            name=self.name,
            supports_trace_id=True,
            supports_tx_id=True,
            supports_raw_query=True,
            configured=configured,
            detail=None if configured else "DD_API_KEY / DD_APP_KEY not set",
        )

    # ── Query translation (mirrors datadog-query.js buildQuery) ────────────────

    def build_query(self, q: LogQuery) -> str | None:
        if q.raw:
            return q.raw
        clauses: list[str] = []
        if q.tx_id and len(q.tx_id) > 1:
            clauses.append(
                f"@x-global-transaction-id:{q.tx_id} OR x-global-transaction-id:{q.tx_id} OR {q.tx_id}"
            )
        if q.trace_id and len(q.trace_id) > 1:
            # Bare trace_id — Datadog reserved attribute. @dd.trace_id returns 0 results.
            clauses.append(f"trace_id:{q.trace_id}")
        if q.service:
            clauses.append(f"service:{q.service}")
        if q.level:
            clauses.append(f"status:{q.level.value}")
        if q.text:
            clauses.append(q.text)
        if not clauses:
            return None
        return " ".join(f"({c})" if " OR " in c else c for c in clauses)

    def deep_link(self, q: LogQuery) -> str | None:
        base = f"https://app.{self.site}/logs?query="
        if q.tx_id:
            return base + f"%40x-global-transaction-id%3A{q.tx_id}"
        if q.trace_id:
            return base + f"trace_id%3A{q.trace_id}"
        if q.raw:
            return base + httpx.QueryParams({"q": q.raw}).get("q", "")
        return base + "status%3Aerror"

    # ── Execution ──────────────────────────────────────────────────────────────

    async def search(self, query: LogQuery) -> LogSearchResult:
        caps = self.capabilities()
        dd_query = self.build_query(query)
        if not caps.configured:
            return LogSearchResult(
                source=self.name,
                query=dd_query or "",
                window=query.window,
                deep_link=self.deep_link(query),
                error=caps.detail,
            )
        if not dd_query:
            return LogSearchResult(
                source=self.name,
                query="",
                window=query.window,
                error="empty query — need text, trace_id, tx_id, or raw",
            )

        body = {
            "filter": {
                "from": query.window.start.isoformat(),
                "to": query.window.end.isoformat(),
                "query": dd_query,
            },
            "page": {"limit": query.limit},
            "sort": "-timestamp",
        }
        headers = {
            "Content-Type": "application/json",
            "DD-API-KEY": self.api_key or "",
            "DD-APPLICATION-KEY": self.app_key or "",
        }
        url = f"https://api.{self.site}/api/v2/logs/events/search"

        try:
            data = await self._post(url, body, headers)
            if data.get("errors") or not isinstance(data.get("data"), list):
                raise ValueError("no usable data")
            records = [self._to_record(item) for item in data["data"]]
            meta = data.get("meta") or {}
            truncated = bool((meta.get("page") or {}).get("after"))
        except httpx.HTTPStatusError as e:
            return LogSearchResult(
                source=self.name,
                query=dd_query,
                window=query.window,
                deep_link=self.deep_link(query),
                error=f"Datadog API HTTP {e.response.status_code}",
            )
        except (httpx.HTTPError, httpx.InvalidURL) as e:
            return LogSearchResult(
                source=self.name,
                query=dd_query,
                window=query.window,
                deep_link=self.deep_link(query),
                error=f"Datadog request failed: {type(e).__name__}",
            )
        except (ValueError, TypeError, AttributeError, KeyError, RecursionError) as e:
            return LogSearchResult(
                source=self.name,
                query=dd_query,
                window=query.window,
                deep_link=self.deep_link(query),
                error=f"Datadog returned an unexpected response ({type(e).__name__})",
            )

        result = LogSearchResult.from_records(
            source=self.name,
            query=dd_query,
            window=query.window,
            records=records,
            deep_link=self.deep_link(query),
        )
        result.truncated = truncated
        if meta.get("status") == "timeout":
            result.error = "Datadog query timed out, results are partial"
        return result

    async def _post(self, url: str, body: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        if self._client is not None:
            resp = await self._client.post(url, json=body, headers=headers, timeout=self._timeout)
            resp.raise_for_status()
            return resp.json()
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(url, json=body, headers=headers)
            resp.raise_for_status()
            return resp.json()

    # ── Mapping native DD log → normalized LogRecord ───────────────────────────

    @staticmethod
    def _to_record(item: dict[str, Any]) -> LogRecord:
        attr = item.get("attributes") or {}
        inner = attr.get("attributes") or {}
        service = attr.get("service") or inner.get("service") or "unknown"
        message = attr.get("message") or inner.get("message") or ""

        tx_id = inner.get("x-global-transaction-id") or inner.get("x_global_transaction_id")
        trace_id = inner.get("trace_id")
        # The upstream header line is the canonical fallback for both ids.
        upstream = parse_error_headers(message)
        if upstream:
            tx_id = tx_id or upstream.get("x-global-transaction-id")
            trace_id = trace_id or upstream.get("x-datadog-trace-id")

        return LogRecord(
            timestamp=_parse_ts(attr.get("timestamp")),
            service=service,
            level=LogLevel.coerce(attr.get("status") or inner.get("status")),
            message=message,
            host=attr.get("host") or inner.get("host"),
            trace_id=str(trace_id) if trace_id else None,
            tx_id=str(tx_id) if tx_id else None,
            source=DatadogLogSource.name,
            attributes={"error_headers": upstream} if upstream else {},
        )


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000.0, tz=timezone.utc)
        at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, OverflowError, OSError):
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)
