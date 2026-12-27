"""logopsy MCP server — exposes the shared service layer as MCP tools.

Run over stdio (the transport Cursor / Claude Desktop use):

    logopsy-mcp
    # or
    python -m logopsy.mcp_server

Tools:
    logopsy_status         — what is firing now across auto-detected services
    logopsy_list_sources   — which backends are registered and configured
    logopsy_search_logs    — single-source query (text / trace / tx / raw)
    logopsy_correlate      — fan a trace or tx id across all configured sources
    logopsy_autopsy        — summarize the last autopsy run, optionally re-enriched

The ``mcp`` package is an optional dependency (``pip install logopsy[mcp]``);
the import is deferred so the rest of the package works without it.
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Any

from logopsy.autopsy import AutopsyArtifactsMissing
from logopsy.config import build_registry, find_autopsy_dir
from logopsy import service
from logopsy import service as service_layer  # `service` is also a tool argument


def _parse_at(at: str | None) -> datetime | None:
    if not at:
        return None
    try:
        return datetime.fromisoformat(at.replace("Z", "+00:00"))
    except ValueError:
        return None


def build_server():
    """Construct the FastMCP server with all tools registered."""
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError as e:  # pragma: no cover
        raise SystemExit(
            "The MCP SDK is required to run the server. Install with: pip install 'logopsy[mcp]'"
        ) from e

    mcp = FastMCP("logopsy")
    # build_registry() loads .env into os.environ. Keep the shell's own variables so
    # logopsy_status never pairs a shell token with a URL from a repo's .env.
    shell_env = dict(os.environ)
    registry = build_registry()

    @mcp.tool()
    def logopsy_list_sources() -> list[dict[str, Any]]:
        """List every registered log source and whether it is configured."""
        return [c.model_dump() for c in service.list_sources(registry)]

    @mcp.tool()
    async def logopsy_status(minutes: int = 60, service: str | None = None) -> dict[str, Any]:
        """What is broken right now across every auto-detected service (Datadog,
        Grafana, Alertmanager, Sentry). Call before digging into logs. ``state`` is
        "unknown" when a service could not be reached: that is not "ok".

        A provider with ``connected: false`` but entries in ``mcp`` was not checked
        here. If that MCP server is already available to you, query it directly."""
        result = await service_layer.system_status(
            minutes=minutes, service=service, env=shell_env
        )
        return result.model_dump(mode="json")

    @mcp.tool()
    async def logopsy_search_logs(
        source: str = "datadog",
        text: str | None = None,
        trace_id: str | None = None,
        tx_id: str | None = None,
        service_name: str | None = None,
        raw: str | None = None,
        minutes: int = 15,
        at: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Search one log source. Provide text, trace_id, tx_id, or a raw backend query.

        ``at`` anchors the time window on an ISO timestamp (e.g. the captured
        error time); otherwise the window is the last ``minutes``.
        """
        result = await service.search_logs(
            registry,
            source=source,
            text=text,
            trace_id=trace_id,
            tx_id=tx_id,
            service=service_name,
            raw=raw,
            minutes=minutes,
            at=_parse_at(at),
            limit=limit,
        )
        return result.model_dump(mode="json")

    @mcp.tool()
    async def logopsy_correlate(
        trace_id: str | None = None,
        tx_id: str | None = None,
        minutes: int = 15,
        at: str | None = None,
    ) -> dict[str, Any]:
        """Correlate one id (trace_id or tx_id) across all configured sources and
        return merged services, error timeline, and derived root-cause findings."""
        result = await service.correlate_id(
            registry, trace_id=trace_id, tx_id=tx_id, minutes=minutes, at=_parse_at(at)
        )
        return result.model_dump(mode="json")

    @mcp.tool()
    async def logopsy_autopsy(
        autopsy_dir: str | None = None,
        enrich: bool = False,
        minutes: int = 15,
    ) -> dict[str, Any]:
        """Summarize the most recent autopsy run produced by the Node spine.

        Set ``enrich=true`` to re-correlate each cluster's id across the
        currently-configured sources (backend-agnostic re-enrichment).
        """
        d = Path(autopsy_dir) if autopsy_dir else find_autopsy_dir()
        if d is None:
            return {"error": "No .claude/autopsy directory found. Run autopsy-run.js first."}
        try:
            return await service.autopsy_summary(
                registry, autopsy_dir=d, enrich=enrich, minutes=minutes
            )
        except AutopsyArtifactsMissing as e:
            return {"error": str(e)}

    return mcp


def main() -> None:
    build_server().run()


if __name__ == "__main__":
    main()
