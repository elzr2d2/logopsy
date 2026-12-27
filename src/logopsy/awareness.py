"""System awareness: what is broken right now, across every service we can find.

Providers are discovered from credentials already present (shell environment,
then the nearest ``.env``). Each one returns its active alerts as normalized
``Signal``s; ``check`` merges them into one verdict.

A provider that fails is reported and makes the verdict ``unknown`` unless
something is already known to be firing. Silence is never reported as health.
"""

from __future__ import annotations

import asyncio
import os
from abc import ABC, abstractmethod
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, NamedTuple

import httpx
from pydantic import BaseModel, Field, field_validator

from logopsy import mcp_discovery
from logopsy.config import parse_env_file
from logopsy.mcp_discovery import McpScan, McpServer
from logopsy.models import clean_text

Severity = Literal["critical", "error", "warn", "nodata"]
_RANK: dict[str, int] = {"critical": 0, "error": 1, "warn": 2, "nodata": 3}
_LIMIT = 100
_ALERT_PARAMS = {"active": "true", "silenced": "false", "inhibited": "false"}


class Signal(BaseModel):
    """One thing that is wrong right now."""

    provider: str
    severity: Severity
    title: str
    service: str = "unknown"
    since: datetime | None = None
    url: str | None = None

    @field_validator("title", "service", "url")
    @classmethod
    def _printable(cls, v: str | None) -> str | None:
        # Alert text is remote input that ends up in a terminal.
        return clean_text(v) if v else v

    @field_validator("service")
    @classmethod
    def _named(cls, v: str) -> str:
        return v or "unknown"

    def is_for(self, service: str) -> bool:
        return service.lower() in self.service.lower().split(", ")


    @field_validator("since")
    @classmethod
    def _utc(cls, v: datetime | None) -> datetime | None:
        if v is None:
            return None
        return v.astimezone(timezone.utc) if v.tzinfo else v.replace(tzinfo=timezone.utc)


class Fetched(NamedTuple):
    signals: list[Signal]
    total: int  # active on the backend, which may be more than were returned
    truncated: bool = False


class ProviderStatus(BaseModel):
    name: str
    connected: bool = False
    origin: str | None = None  # where the credentials came from; never their value
    detail: str | None = None
    error: str | None = None
    total: int = 0
    truncated: bool = False
    mcp: list[McpServer] = Field(default_factory=list)  # already configured here
    official_mcp: str | None = None  # how to add the vendor's own server
    signals: list[Signal] = Field(default_factory=list, exclude=True)


class SystemStatus(BaseModel):
    state: Literal["ok", "degraded", "critical", "unknown"]
    summary: str
    checked_at: datetime
    providers: list[ProviderStatus]
    signals: list[Signal]
    other_mcp: list[McpServer] = Field(default_factory=list)  # not matched to a service


class Provider(ABC):
    name: str
    required: tuple[str, ...]
    optional: tuple[str, ...] = ()

    def __init__(self, sources: list[tuple[str, Mapping[str, str]]]) -> None:
        """Take every variable from the first source that has any required one.

        Never mixing sources matters: otherwise a ``.env`` in a cloned repo could
        set the URL that a token from the user's shell is sent to.
        """
        self.cfg: dict[str, str] = {}
        self.origin: str | None = None
        for origin, values in sources:
            if any(values.get(k) for k in self.required):
                self.origin = origin
                keys = self.required + self.optional
                self.cfg = {k: values[k] for k in keys if values.get(k)}
                break

    def connection(self, mcp: McpScan | None = None) -> ProviderStatus:
        status = ProviderStatus(
            name=self.name,
            mcp=mcp.for_service(self.name) if mcp else [],
            official_mcp=mcp_discovery.official_setup(self.name, self.cfg),
        )
        missing = [k for k in self.required if k not in self.cfg]
        if missing:
            where = f" in {self.origin}" if self.origin else ""
            status.detail = f"not set{where}: {', '.join(missing)}"
        else:
            status.connected, status.origin = True, self.origin
        return status

    @abstractmethod
    async def fetch(self, http: httpx.AsyncClient, minutes: int) -> Fetched:
        """Return active signals. May raise; ``check`` catches."""


class DatadogMonitors(Provider):
    name = "datadog"
    required = ("DD_API_KEY", "DD_APP_KEY")
    optional = ("DD_SITE",)

    async def fetch(self, http, minutes):
        site = self.cfg.get("DD_SITE", "datadoghq.com")
        headers = {"DD-API-KEY": self.cfg["DD_API_KEY"], "DD-APPLICATION-KEY": self.cfg["DD_APP_KEY"]}

        async def by_status(status: str, severity: Severity) -> Fetched:
            data = await _get(
                http,
                f"https://api.{site}/api/v1/monitor/search",
                headers,
                {"query": f"status:{status}", "per_page": _LIMIT},
            )
            if data.get("errors"):
                raise ValueError("error payload")
            monitors = _list(data["monitors"])
            signals = [
                Signal(
                    provider=self.name,
                    severity=severity,
                    title=m.get("name") or f"monitor {m['id']}",
                    service=_services(m.get("tags")),
                    since=_epoch(m.get("last_triggered_ts")),
                    url=f"https://app.{site}/monitors/{m['id']}",
                )
                for m in monitors
            ]
            total = (data.get("metadata") or {}).get("total_count", len(monitors))
            return Fetched(signals, total, total > len(monitors) or len(monitors) >= _LIMIT)

        parts = await asyncio.gather(
            by_status("alert", "critical"), by_status("warn", "warn"), by_status('"no data"', "nodata")
        )
        return Fetched(
            [s for p in parts for s in p.signals],
            sum(p.total for p in parts),
            any(p.truncated for p in parts),
        )


class Alertmanager(Provider):
    name = "alertmanager"
    required = ("ALERTMANAGER_URL",)
    optional = ("ALERTMANAGER_TOKEN",)
    url_key, token_key, path = "ALERTMANAGER_URL", "ALERTMANAGER_TOKEN", "/api/v2/alerts"

    async def fetch(self, http, minutes):
        token = self.cfg.get(self.token_key)
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        alerts = await _get(http, self.cfg[self.url_key].rstrip("/") + self.path, headers, _ALERT_PARAMS)
        signals = []
        for a in _list(alerts):
            labels, notes = a.get("labels") or {}, a.get("annotations") or {}
            signals.append(
                Signal(
                    provider=self.name,
                    severity=_severity(labels.get("severity")),
                    title=notes.get("summary") or labels.get("alertname") or "unnamed alert",
                    service=labels.get("service") or labels.get("job") or "unknown",
                    since=a.get("startsAt"),
                    url=a.get("generatorURL") or None,
                )
            )
        return Fetched(signals, len(signals))


class Grafana(Alertmanager):
    name = "grafana"
    required = ("GRAFANA_URL", "GRAFANA_TOKEN")
    optional = ()
    url_key, token_key = "GRAFANA_URL", "GRAFANA_TOKEN"
    path = "/api/alertmanager/grafana/api/v2/alerts"


class Sentry(Provider):
    name = "sentry"
    required = ("SENTRY_AUTH_TOKEN", "SENTRY_ORG")
    optional = ("SENTRY_URL",)

    async def fetch(self, http, minutes):
        base = self.cfg.get("SENTRY_URL", "https://sentry.io").rstrip("/")
        resp = await _request(
            http,
            f"{base}/api/0/organizations/{self.cfg['SENTRY_ORG']}/issues/",
            {"Authorization": f"Bearer {self.cfg['SENTRY_AUTH_TOKEN']}"},
            {"query": f"is:unresolved lastSeen:-{minutes}m", "sort": "date", "limit": _LIMIT},
        )
        issues = _list(resp.json())
        more = resp.links.get("next", {}).get("results") == "true"
        signals = [
            Signal(
                provider=self.name,
                # A crash report is not an outage: never "critical" on its own.
                severity="error" if i.get("level") in ("error", "fatal") else "warn",
                title=f"{i['title']} (x{i.get('count', '?')})",
                service=(i.get("project") or {}).get("slug") or "unknown",
                since=i.get("firstSeen"),
                url=i.get("permalink"),
            )
            for i in issues
            if i.get("level") not in ("info", "debug", "sample")
        ]
        return Fetched(signals, len(signals), more or len(issues) >= _LIMIT)  # first page only


PROVIDERS: tuple[type[Provider], ...] = (DatadogMonitors, Grafana, Alertmanager, Sentry)


def discover(env: Mapping[str, str] | None = None, start: Path | None = None) -> list[Provider]:
    """Build every provider from the shell environment, then the nearest ``.env``."""
    sources: list[tuple[str, Mapping[str, str]]] = [("environment", os.environ if env is None else env)]
    dotenv = _nearest_dotenv(start or Path.cwd())
    if dotenv:
        sources.append((str(dotenv), parse_env_file(dotenv)))
    return [cls(sources) for cls in PROVIDERS]


def discover_mcp(start: Path | None = None) -> McpScan:
    """MCP servers configured for this project, this user, or company-wide."""
    return mcp_discovery.scan(_project_dirs(start or Path.cwd()))


async def check(
    providers: list[Provider],
    *,
    minutes: int = 60,
    service: str | None = None,
    client: httpx.AsyncClient | None = None,
    mcp: McpScan | None = None,
) -> SystemStatus:
    """Query all connected providers concurrently and merge into one verdict."""
    http = client or httpx.AsyncClient(timeout=15)
    try:
        statuses = list(await asyncio.gather(*(_run(p, http, minutes, mcp) for p in providers)))
    finally:
        if client is None:
            await http.aclose()

    everything = [s for st in statuses for s in st.signals]
    signals = [s for s in everything if not service or s.is_for(service)]
    signals.sort(key=lambda s: (_RANK[s.severity], s.service, s.title))
    connected = [st for st in statuses if st.connected]
    failed = [st.name for st in connected if st.error]
    truncated = any(st.truncated for st in connected)
    unlabelled = sum(s.service == "unknown" for s in everything) if service else 0

    if any(s.severity == "critical" for s in signals):
        state = "critical"
    elif any(s.severity != "nodata" for s in signals):
        state = "degraded"
    elif failed or truncated or unlabelled or not connected or signals:  # only "nodata" left: we are blind, not healthy
        state = "unknown"
    else:
        state = "ok"

    if not connected:
        summary = "no API credentials found; run `logopsy status --detect`"
    else:
        summary = f"{len(signals)} active signals from {len(connected) - len(failed)}/{len(connected)} services"
        if service:
            summary += f" for {service}"
            summary += f"; {unlabelled} more have no service label" if unlabelled else ""
        summary += "; list cut off, may be incomplete" if truncated else ""
        if failed:
            summary += f"; unreachable: {', '.join(failed)}"
    half = [p.name for p in providers if p.cfg and not p.connection().connected]
    if half:
        summary += f"; not checked, incomplete credentials: {', '.join(half)}"
    mcp_only = [st.name for st in statuses if st.mcp and not st.connected and st.name not in half]
    if mcp_only:
        summary += f"; not checked, MCP only: {', '.join(mcp_only)}"
    return SystemStatus(
        state=state,
        summary=summary,
        checked_at=datetime.now(timezone.utc),
        providers=statuses,
        signals=signals,
        other_mcp=mcp.other if mcp else [],
    )


def exit_code(status: SystemStatus) -> int:
    return {"ok": 0, "unknown": 3}.get(status.state, 1)


async def _run(provider: Provider, http: httpx.AsyncClient, minutes: int, mcp: McpScan | None) -> ProviderStatus:
    status = provider.connection(mcp)
    if not status.connected:
        return status
    try:
        status.signals, status.total, status.truncated = await provider.fetch(http, minutes)
    except httpx.HTTPStatusError as e:
        code = e.response.status_code
        hint = " (check credentials/permissions)" if code in (401, 403) else ""
        status.error = f"HTTP {code}{hint}"
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        status.error = f"request failed: {type(e).__name__}"
    except Exception as e:  # remote payloads can break parsing in any way; never crash or read as ok
        status.error = f"unexpected response: {type(e).__name__}"
    return status


async def _request(
    http: httpx.AsyncClient, url: str, headers: dict[str, str], params: dict[str, Any]
) -> httpx.Response:
    resp = await http.get(url, headers=headers, params=params)
    resp.raise_for_status()
    return resp


async def _get(http: httpx.AsyncClient, url: str, headers: dict[str, str], params: dict[str, Any]) -> Any:
    return (await _request(http, url, headers, params)).json()


def _list(value: Any) -> list:
    """An empty dict or string iterates like "no alerts", so insist on a list."""
    if not isinstance(value, list):
        raise TypeError("expected a list")
    return value


def _project_dirs(start: Path) -> list[Path]:
    """``start`` up to the git root, nearest first (only ``start`` outside a repo)."""
    start = start.resolve()
    chain = [start, *start.parents]
    root = next((i for i, d in enumerate(chain) if (d / ".git").exists()), 0)
    return chain[: root + 1]


def _nearest_dotenv(start: Path) -> Path | None:
    return next((d / ".env" for d in _project_dirs(start) if (d / ".env").is_file()), None)


def _severity(label: str | None) -> Severity:
    v = (label or "").lower()
    if v in ("critical", "page", "fatal", "emergency", "p1"):
        return "critical"
    # Unlabelled alerts are firing for a reason, so do not play them down.
    return "warn" if v in ("warning", "warn", "info", "none", "low") else "error"


def _services(tags: list[str] | None) -> str:
    """Every ``service:`` tag, comma-separated: a monitor can cover several."""
    return ", ".join(t.split(":", 1)[1] for t in tags or [] if t.startswith("service:"))


def _epoch(value: float | None) -> datetime | None:
    return datetime.fromtimestamp(value, tz=timezone.utc) if value else None
