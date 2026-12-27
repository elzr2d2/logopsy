"""Shared service layer.

The CLI and the MCP server are thin shells over this module — neither contains
business logic. Every operation here takes an explicit ``SourceRegistry`` so it
is trivially testable with a fake source and has no global state.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

from logopsy import autopsy as autopsy_reader
from logopsy import awareness
from logopsy import history as history_store
from logopsy.correlate import correlate, derive_findings
from logopsy.models import (
    AutopsyCluster,
    AutopsyReport,
    CorrelationResult,
    LogQuery,
    LogSearchResult,
    SourceCapabilities,
    TimeWindow,
)
from logopsy.sources.base import SourceRegistry


def list_sources(registry: SourceRegistry) -> list[SourceCapabilities]:
    """Capabilities + configured-state for every registered adapter."""
    return [s.capabilities() for s in registry.all()]


async def system_status(
    *, minutes: int = 60, service: str | None = None, env: Mapping[str, str] | None = None
) -> awareness.SystemStatus:
    """What is firing now across every auto-detected service.

    Pass ``env`` when a ``.env`` was already loaded into ``os.environ``: discovery
    must see the shell's own variables to keep the two apart.
    """
    return await awareness.check(
        awareness.discover(env), minutes=minutes, service=service, mcp=awareness.discover_mcp()
    )


def detect_services() -> dict:
    """What ``system_status`` would use, without any network call."""
    mcp = awareness.discover_mcp()
    return {
        "providers": [p.connection(mcp) for p in awareness.discover()],
        "other_mcp": mcp.other,
        "unreadable": mcp.unreadable,
    }


async def search_logs(
    registry: SourceRegistry,
    *,
    source: str,
    text: str | None = None,
    trace_id: str | None = None,
    tx_id: str | None = None,
    service: str | None = None,
    raw: str | None = None,
    minutes: int = 15,
    at: datetime | None = None,
    limit: int = 100,
) -> LogSearchResult:
    """Run a single-source query. ``source`` must name a registered adapter."""
    adapter = registry.get(source)
    window = TimeWindow.around(at, minutes) if at else TimeWindow.last(minutes)
    query = LogQuery(
        text=text,
        trace_id=trace_id,
        tx_id=tx_id,
        service=service,
        raw=raw,
        window=window,
        limit=limit,
    )
    return await adapter.search(query)


async def correlate_id(
    registry: SourceRegistry,
    *,
    trace_id: str | None = None,
    tx_id: str | None = None,
    minutes: int = 15,
    at: datetime | None = None,
) -> CorrelationResult:
    """Correlate one id across all configured sources."""
    window = TimeWindow.around(at, minutes) if at else TimeWindow.last(minutes)
    return await correlate(registry, trace_id=trace_id, tx_id=tx_id, window=window)


async def correlate_cluster(
    registry: SourceRegistry,
    report: AutopsyReport,
    cluster: AutopsyCluster,
    *,
    minutes: int = 15,
) -> CorrelationResult | None:
    """Correlate a cluster's id around the time it failed (None when it has no id)."""
    if not cluster.correlation_id:
        return None
    return await correlate(
        registry,
        tx_id=cluster.tx_id,
        trace_id=None if cluster.tx_id else cluster.trace_id,
        window=report.window_for(cluster, minutes),
    )


def load_autopsy(autopsy_dir: Path) -> AutopsyReport:
    """Load the last autopsy report and snapshot it into run history.

    The single entry point for "read the spine's artifact" — every read feeds
    the history the command center draws from."""
    report = autopsy_reader.load_report(autopsy_dir)
    history_store.snapshot_report(autopsy_dir, report)
    return report


def autopsy_history(autopsy_dir: Path) -> list[AutopsyReport]:
    """Snapshotted runs, newest first."""
    return history_store.load_history(autopsy_dir)


async def autopsy_summary(
    registry: SourceRegistry,
    *,
    autopsy_dir: Path,
    enrich: bool = False,
    minutes: int = 15,
) -> dict:
    """Load the last autopsy report; optionally re-correlate each cluster's id
    across the currently-configured sources (backend-agnostic re-enrichment)."""
    report: AutopsyReport = load_autopsy(autopsy_dir)
    summary: dict = {
        "generatedAt": report.generatedAt,
        "clusterCount": report.clusterCount,
        "datadogQueried": report.datadogQueried,
        "clusters": [],
    }
    for cluster in report.clusters:
        entry: dict = {
            "endpoint": f"{cluster.method} {cluster.url}",
            "status": cluster.status,
            "tx_id": cluster.tx_id,
            "trace_id": cluster.trace_id,
            "tests_affected": len(cluster.tests),
        }
        corr = await correlate_cluster(registry, report, cluster, minutes=minutes) if enrich else None
        if corr:
            entry["findings"] = derive_findings(
                corr.merged_errors, status=cluster.status, per_source=corr.per_source
            )
            entry["services"] = corr.merged_services
        summary["clusters"].append(entry)
    return summary
