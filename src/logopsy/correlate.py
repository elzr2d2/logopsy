"""Correlation engine — fan one id out across every configured source and merge.

This is the source-agnostic generalization of ``autopsy-run.js`` ::
``queryDatadog`` + ``analyzeCluster``. It runs each adapter concurrently,
de-dupes records, builds a merged service rollup, and derives the same
root-cause findings the Node spine produced — but over *any* backend.
"""

from __future__ import annotations

import asyncio
import re

from logopsy.models import (
    CorrelationResult,
    LogLevel,
    LogQuery,
    LogRecord,
    LogSearchResult,
    TimeWindow,
    clean_text,
)
from logopsy.sources.base import SourceRegistry


async def correlate(
    registry: SourceRegistry,
    *,
    trace_id: str | None = None,
    tx_id: str | None = None,
    window: TimeWindow | None = None,
) -> CorrelationResult:
    """Correlate a single id across all configured sources.

    Adapters run concurrently and a failing one never blocks the others — its
    failure is captured in that source's ``LogSearchResult.error``.
    """
    if not trace_id and not tx_id:
        raise ValueError("correlate() needs trace_id or tx_id")

    corr_id = tx_id or trace_id
    id_kind = "tx_id" if tx_id else "trace_id"
    win = window or TimeWindow.last(15)
    query = LogQuery(trace_id=trace_id, tx_id=tx_id, window=win)

    sources = registry.configured()
    results: list[LogSearchResult]
    if sources:
        results = list(
            await asyncio.gather(*(s.search(query) for s in sources))
        )
    else:
        results = []

    merged_services: dict[str, int] = {}
    merged_errors: list[LogRecord] = []
    for r in results:
        for svc, n in r.services.items():
            merged_services[svc] = merged_services.get(svc, 0) + n
        merged_errors.extend(r.errors)

    merged_errors = _dedupe_errors(merged_errors)
    findings = derive_findings(merged_errors, status=None, per_source=results)

    return CorrelationResult(
        correlation_id=corr_id or "",
        id_kind=id_kind,
        window=win,
        per_source=results,
        merged_services=merged_services,
        merged_errors=merged_errors,
        findings=findings,
    )


def _dedupe_errors(errors: list[LogRecord]) -> list[LogRecord]:
    """De-dupe by (timestamp, service, message-prefix), then sort by time."""
    seen: set[str] = set()
    out: list[LogRecord] = []
    for e in errors:
        key = f"{e.timestamp}|{e.service}|{e.message[:80]}"
        if key in seen:
            continue
        seen.add(key)
        out.append(e)
    out.sort(key=lambda r: (r.timestamp is None, r.timestamp))
    return out


# ── Root-cause heuristics (ported from autopsy-run.js analyzeCluster) ─────────

_RULES: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"x-ibm-client-id=\[\]"),
        "**IBM API Gateway creds missing** — `x-ibm-client-id` empty on mTLS request. "
        "Backend must configure IBM client credentials in this env.",
    ),
    (
        re.compile(r"tppMessages.*ERROR", re.IGNORECASE),
        "Upstream gateway returned `tppMessages[category=ERROR]` — downstream service "
        "rejected the request.",
    ),
    (
        re.compile(r"Caught Internal Server Error", re.IGNORECASE),
        "Server-side exception caught — full stack should be in the APM trace.",
    ),
    (
        re.compile(r"timeout|timed out", re.IGNORECASE),
        "Timeout detected — investigate downstream service latency or network policy.",
    ),
    (
        re.compile(r"UnknownHostException|Name or service not known", re.IGNORECASE),
        "DNS / service-registry failure — pod may be missing a K8s Service object. Escalate to DevOps.",
    ),
    (
        re.compile(r"Rolling back", re.IGNORECASE),
        "Rollback / compensation fired — an operation was attempted then reverted.",
    ),
]


def derive_findings(
    errors: list[LogRecord],
    *,
    status: int | None,
    per_source: list[LogSearchResult] | None = None,
) -> list[str]:
    """Turn an error timeline into human-readable findings. Pure; no I/O.

    Pass ``per_source`` so a source that failed, or having none at all, is
    reported as such instead of as an absence of errors.
    """
    all_msg = "\n".join(e.message for e in errors)
    findings = [text for pattern, text in _RULES if pattern.search(all_msg)]

    if re.search(r"code=Unauthorized", all_msg) and status == 500:
        findings.append(
            "`code=Unauthorized` returned with HTTP 500 — likely auth failure leaking as a "
            "server error (should be 401)."
        )

    failed = [f"{r.source} ({r.error})" for r in per_source or [] if r.error]
    truncated = any(r.truncated for r in per_source or [])
    total = sum(r.total for r in per_source or [])
    if errors:
        first = errors[0]  # callers pass errors oldest first
        message = clean_text(first.message)
        message = message[:200] + "…" if len(message) > 200 else message
        findings.append(f"First error came from **{first.service}**: {message}")
        if truncated:
            findings.append("The failure may start earlier: older logs were not read — narrow the window.")
    elif per_source == []:
        findings.append("No log source is configured, so nothing was searched. Run `logopsy sources`.")
    elif truncated:
        findings.append(
            "No errors among the newest logs, but older ones were not read — narrow the window."
        )
    elif not failed and total:
        findings.append(
            f"No error-level logs among {total} log line{'s' if total > 1 else ''}. The cause may be a "
            "slow call or a missing step: compare with a request that worked."
        )
    elif not failed:
        findings.append("No error-level logs found in window — widen the time window or check the id.")
    if failed:
        findings.append(f"Logs incomplete, could not query: {', '.join(failed)}.")
    return findings


def service_chain(errors: list[LogRecord]) -> list[str]:
    """Ordered list of distinct services that emitted errors (oldest → newest)."""
    chain: list[str] = []
    for e in errors:
        if e.service not in chain:
            chain.append(e.service)
    return chain


def merged_error_level_count(result: CorrelationResult) -> int:
    return sum(
        1 for e in result.merged_errors if e.level in (LogLevel.ERROR, LogLevel.CRITICAL)
    )
