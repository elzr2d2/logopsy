"""logopsy CLI — thin Typer shell over logopsy.service.

    logopsy status
    logopsy sources
    logopsy search --source datadog --trace 1234567890123456789 --minutes 30
    logopsy trace 1234567890123456789
    logopsy tx 0123456789abcdef01234567
    logopsy autopsy --enrich
"""

from __future__ import annotations

import asyncio
import json
import tempfile
import webbrowser
from datetime import datetime
from pathlib import Path

import typer

from logopsy.autopsy import AutopsyArtifactsMissing
from logopsy.config import build_registry, find_autopsy_dir
from logopsy.models import CorrelationResult, LogSearchResult
from logopsy import service

app = typer.Typer(
    add_completion=False,
    help="Log autopsy across any observability backend (Datadog first).",
    no_args_is_help=True,
)


def _registry():
    return build_registry()


def _emit(obj, as_json: bool) -> None:
    if as_json:
        payload = obj.model_dump(mode="json") if hasattr(obj, "model_dump") else obj
        typer.echo(json.dumps(payload, indent=2, default=str))


def _default_report_path() -> Path:
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    base = Path(tempfile.gettempdir()) / "logopsy"
    base.mkdir(parents=True, exist_ok=True)
    return base / f"report-{ts}.html"


def _write_and_open(html: str, *, out: Path | None, no_open: bool) -> Path:
    """Write the report to ``out`` (or a temp path), print it, open in a browser
    unless suppressed. The single side-effecting sink for every --dashboard path."""
    path = out or _default_report_path()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html, encoding="utf-8")
    typer.echo(f"report written: {path}")
    if not no_open:
        webbrowser.open(path.as_uri())
    return path


@app.command()
def sources(json_out: bool = typer.Option(False, "--json", help="Emit JSON.")) -> None:
    """List registered log sources and whether each is configured."""
    caps = service.list_sources(_registry())
    if json_out:
        typer.echo(json.dumps([c.model_dump() for c in caps], indent=2))
        return
    for c in caps:
        mark = "✓" if c.configured else "✗"
        detail = "" if c.configured else f"  ({c.detail})"
        typer.echo(f"  {mark} {c.name}{detail}")


@app.command()
def status(
    minutes: int = typer.Option(60, "--minutes", "-m", min=1, help="Look-back for event-based services (Sentry)."),
    service_name: str = typer.Option(None, "--service", help="Only show signals for this service."),
    detect: bool = typer.Option(False, "--detect", help="Show what was auto-detected; no network calls."),
    check: bool = typer.Option(False, "--check", help="Exit 1 if anything is firing, 3 if state is unknown."),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """What is broken right now, across every auto-detected service."""
    from logopsy import awareness

    providers = awareness.discover()
    mcp = awareness.discover_mcp()
    if detect:
        rows = [p.connection(mcp) for p in providers]
        if json_out:
            typer.echo(json.dumps([r.model_dump() for r in rows], indent=2))
            return
        for r in rows:
            mark = "✓" if r.connected else "✗"
            typer.echo(f"  {mark} {r.name}  ({r.origin if r.connected else r.detail})")
            for m in r.mcp:
                kind = "official" if m.official else "custom"
                typer.echo(f"      MCP: {m.name}  {kind}, {m.transport} {m.target}  ({m.found_in})")
            if not r.mcp:
                typer.echo(f"      MCP: none configured; official: {r.official_mcp or 'none known'}")
        if mcp.other:
            typer.echo(f"  other MCP servers, not matched: {', '.join(m.name for m in mcp.other)}")
        for path in mcp.unreadable:
            typer.secho(f"  ! could not parse {path}", fg="yellow")
        return
    result = asyncio.run(awareness.check(providers, minutes=minutes, service=service_name, mcp=mcp))
    if json_out:
        _emit(result, True)
    else:
        _print_status(result)
    if check:
        raise typer.Exit(awareness.exit_code(result))


@app.command()
def search(
    source: str = typer.Option("datadog", "--source", "-s"),
    text: str = typer.Option(None, "--text"),
    trace: str = typer.Option(None, "--trace"),
    tx: str = typer.Option(None, "--tx"),
    service_name: str = typer.Option(None, "--service"),
    raw: str = typer.Option(None, "--raw", help="Pass-through backend query string."),
    minutes: int = typer.Option(15, "--minutes", "-m"),
    at: datetime = typer.Option(None, "--at", help="Anchor window on this ISO timestamp."),
    limit: int = typer.Option(100, "--limit"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Run a single-source log search."""
    result: LogSearchResult = asyncio.run(
        service.search_logs(
            _registry(),
            source=source,
            text=text,
            trace_id=trace,
            tx_id=tx,
            service=service_name,
            raw=raw,
            minutes=minutes,
            at=at,
            limit=limit,
        )
    )
    if json_out:
        _emit(result, True)
        return
    _print_search(result)


@app.command()
def trace(
    trace_id: str = typer.Argument(...),
    minutes: int = typer.Option(15, "--minutes", "-m"),
    at: datetime = typer.Option(None, "--at"),
    json_out: bool = typer.Option(False, "--json"),
    dashboard: bool = typer.Option(False, "--dashboard", help="Render an HTML report and open it."),
    no_open: bool = typer.Option(False, "--no-open", help="Write the report but do not open a browser."),
    out: Path = typer.Option(None, "--out", help="Report path (default: temp dir)."),
) -> None:
    """Correlate a trace id across all configured sources."""
    reg = _registry()
    result = asyncio.run(service.correlate_id(reg, trace_id=trace_id, minutes=minutes, at=at))
    if dashboard:
        from logopsy import render
        html = render.render_correlation(result, sources=service.list_sources(reg))
        _write_and_open(html, out=out, no_open=no_open)
        return
    _emit_correlation(result, json_out)


@app.command()
def tx(
    tx_id: str = typer.Argument(...),
    minutes: int = typer.Option(15, "--minutes", "-m"),
    at: datetime = typer.Option(None, "--at"),
    json_out: bool = typer.Option(False, "--json"),
    dashboard: bool = typer.Option(False, "--dashboard", help="Render an HTML report and open it."),
    no_open: bool = typer.Option(False, "--no-open", help="Write the report but do not open a browser."),
    out: Path = typer.Option(None, "--out", help="Report path (default: temp dir)."),
) -> None:
    """Correlate an x-global-transaction-id across all configured sources."""
    reg = _registry()
    result = asyncio.run(service.correlate_id(reg, tx_id=tx_id, minutes=minutes, at=at))
    if dashboard:
        from logopsy import render
        html = render.render_correlation(result, sources=service.list_sources(reg))
        _write_and_open(html, out=out, no_open=no_open)
        return
    _emit_correlation(result, json_out)


@app.command()
def autopsy(
    path: Path = typer.Option(None, "--dir", help="Path to .claude/autopsy (auto-detected)."),
    enrich: bool = typer.Option(False, "--enrich", help="Re-correlate each cluster across sources."),
    minutes: int = typer.Option(15, "--minutes", "-m"),
    json_out: bool = typer.Option(False, "--json"),
    dashboard: bool = typer.Option(False, "--dashboard", help="Render an HTML report and open it."),
    no_open: bool = typer.Option(False, "--no-open", help="Write the report but do not open a browser."),
    out: Path = typer.Option(None, "--out", help="Report path (default: temp dir)."),
) -> None:
    """Summarize the last autopsy run (from the Node spine's artifacts).

    Three output modes: text (default), ``--json`` (raw summary), and
    ``--dashboard`` (a self-contained HTML report).
    """
    autopsy_dir = path or find_autopsy_dir()
    if autopsy_dir is None:
        typer.secho("No .claude/autopsy directory found. Run autopsy-run.js first.", fg="red")
        raise typer.Exit(2)
    reg = _registry()
    if dashboard:
        from logopsy import render
        try:
            report = service.load_autopsy(autopsy_dir)
        except AutopsyArtifactsMissing as e:
            typer.secho(str(e), fg="red")
            raise typer.Exit(2)
        correlations = _enrich_clusters(reg, report, minutes)
        html = render.render_autopsy(report, correlations, sources=service.list_sources(reg))
        _write_and_open(html, out=out, no_open=no_open)
        return

    try:
        result = asyncio.run(
            service.autopsy_summary(reg, autopsy_dir=autopsy_dir, enrich=enrich, minutes=minutes)
        )
    except AutopsyArtifactsMissing as e:
        typer.secho(str(e), fg="red")
        raise typer.Exit(2)
    if json_out:
        typer.echo(json.dumps(result, indent=2, default=str))
        return
    _print_autopsy(result)


def _enrich_clusters(reg, report, minutes: int) -> list:
    """Re-correlate each cluster's id across configured sources (None when no id)."""
    correlations = []
    for cluster in report.clusters:
        if cluster.correlation_id:
            correlations.append(asyncio.run(service.correlate_id(
                reg,
                tx_id=cluster.tx_id,
                trace_id=None if cluster.tx_id else cluster.trace_id,
                minutes=minutes,
            )))
        else:
            correlations.append(None)
    return correlations


@app.command()
def dashboard(
    path: Path = typer.Option(None, "--dir", help="Path to .claude/autopsy (auto-detected)."),
    minutes: int = typer.Option(15, "--minutes", "-m"),
    no_open: bool = typer.Option(False, "--no-open", help="Write the report but do not open a browser."),
    out: Path = typer.Option(None, "--out", help="Report path (default: temp dir)."),
) -> None:
    """Open the command center: run history + latest-run triage in one page."""
    from logopsy import command_center

    autopsy_dir = path or find_autopsy_dir()
    if autopsy_dir is None:
        typer.secho("No .claude/autopsy directory found. Run autopsy-run.js first.", fg="red")
        raise typer.Exit(2)
    reg = _registry()
    try:
        report = service.load_autopsy(autopsy_dir)
    except AutopsyArtifactsMissing:
        report = None
    correlations = _enrich_clusters(reg, report, minutes) if report else []
    history = service.autopsy_history(autopsy_dir)
    html = command_center.render_command_center(
        report, correlations, history, sources=service.list_sources(reg)
    )
    _write_and_open(html, out=out, no_open=no_open)


# ── pretty printers ───────────────────────────────────────────────────────────


def _print_status(r) -> None:
    colors = {"ok": "green", "degraded": "yellow", "critical": "red", "unknown": "magenta"}
    typer.secho(f"{r.state.upper()}  {r.summary}", fg=colors[r.state], bold=True)
    for p in r.providers:
        if not p.connected:
            continue
        if p.error:
            typer.secho(f"  ! {p.name}: {p.error}", fg="magenta")
        else:
            more = f" (showing {len(p.signals)} of {p.total})" if p.total > len(p.signals) else ""
            typer.echo(f"  ✓ {p.name}: {p.total} active{more}")
    for s in r.signals:
        since = f"  since {s.since:%Y-%m-%d %H:%M}Z" if s.since else ""
        typer.echo(f"  [{s.severity}] {s.service}: {s.title}{since}  ({s.provider})")
        if s.url:
            typer.echo(f"      {s.url}")


def _print_search(r: LogSearchResult) -> None:
    typer.echo(f"[{r.source}] query: {r.query}")
    typer.echo(f"  window: {r.window.start.isoformat()} → {r.window.end.isoformat()}")
    if r.error:
        typer.secho(f"  error: {r.error}", fg="yellow")
        if r.deep_link:
            typer.echo(f"  manual lookup: {r.deep_link}")
        return
    typer.echo(f"  logs: {r.total}  services: {r.services}")
    if r.tx_ids:
        typer.echo(f"  tx-ids: {', '.join(r.tx_ids)}")
    if r.trace_ids:
        typer.echo(f"  trace-ids: {', '.join(r.trace_ids)}")
    for e in r.errors[:10]:
        ts = e.timestamp.isoformat() if e.timestamp else "—"
        typer.echo(f"    [{ts}] {e.service}: {e.message[:200]}")
    if r.deep_link:
        typer.echo(f"  link: {r.deep_link}")


def _print_autopsy(summary: dict) -> None:
    typer.echo(f"autopsy · generated {summary.get('generatedAt')} · clusters {summary.get('clusterCount')}")
    for c in summary.get("clusters", []):
        typer.echo(f"  {c.get('endpoint')}  [{c.get('status')}]  tests={c.get('tests_affected')}")
        for f in c.get("findings", []) or []:
            typer.echo(f"    • {f}")


def _emit_correlation(r: CorrelationResult, json_out: bool) -> None:
    if json_out:
        _emit(r, True)
        return
    typer.echo(f"correlation {r.id_kind}={r.correlation_id}")
    typer.echo(f"  window: {r.window.start.isoformat()} → {r.window.end.isoformat()}")
    typer.echo(f"  sources queried: {len(r.per_source)}")
    for s in r.per_source:
        status = s.error or f"{s.total} logs"
        typer.echo(f"    - {s.source}: {status}")
    if r.merged_services:
        typer.echo(f"  services: {r.merged_services}")
    typer.echo("  findings:")
    for f in r.findings:
        typer.echo(f"    • {f}")
    for e in r.merged_errors[:10]:
        ts = e.timestamp.isoformat() if e.timestamp else "—"
        typer.echo(f"    [{ts}] {e.service}: {e.message[:200]}")


if __name__ == "__main__":
    app()
