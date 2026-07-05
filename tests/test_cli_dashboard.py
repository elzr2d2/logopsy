"""Dashboard wiring: file is written, --no-open suppresses the browser launch."""
from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

import logopsy.cli as cli
from logopsy.cli import app

runner = CliRunner()


# ── Task 7: _write_and_open ────────────────────────────────────────────────


def test_write_and_open_writes_file_and_respects_no_open(tmp_path, monkeypatch, capsys):
    opened = []
    monkeypatch.setattr(cli.webbrowser, "open", lambda url: opened.append(url))
    out = tmp_path / "report.html"
    path = cli._write_and_open("<!doctype html><html></html>", out=out, no_open=True)
    assert Path(path).read_text(encoding="utf-8").startswith("<!doctype html>")
    assert opened == []                       # --no-open: never launched
    assert str(out) in capsys.readouterr().out  # path always printed


def test_write_and_open_launches_browser_when_allowed(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(cli.webbrowser, "open", lambda url: opened.append(url))
    out = tmp_path / "r.html"
    cli._write_and_open("<x>", out=out, no_open=False)
    assert len(opened) == 1


# ── Task 8: trace / tx --dashboard ─────────────────────────────────────────


def test_trace_dashboard_writes_html(tmp_path, monkeypatch):
    # Force the CLI's registry to the fake one so no real Datadog call happens.
    from tests.conftest import FakeLogSource
    from logopsy.models import LogLevel, LogRecord
    from logopsy.sources.base import SourceRegistry

    rec = LogRecord(service="svc", level=LogLevel.ERROR,
                    message="x-ibm-client-id=[] boom", trace_id="TR1")
    reg = SourceRegistry(); reg.register(FakeLogSource([rec]))
    monkeypatch.setattr("logopsy.cli._registry", lambda: reg)
    monkeypatch.setattr("logopsy.cli.webbrowser.open", lambda url: None)

    out = tmp_path / "t.html"
    res = runner.invoke(app, ["trace", "TR1", "--dashboard", "--no-open", "--out", str(out)])
    assert res.exit_code == 0, res.output
    body = out.read_text(encoding="utf-8")
    assert body.startswith("<!doctype html>") and "IBM API Gateway creds missing" in body


def test_tx_dashboard_writes_html(tmp_path, monkeypatch):
    from tests.conftest import FakeLogSource
    from logopsy.models import LogLevel, LogRecord
    from logopsy.sources.base import SourceRegistry

    rec = LogRecord(service="svc", level=LogLevel.ERROR,
                    message="x-ibm-client-id=[] boom", tx_id="TX1")
    reg = SourceRegistry(); reg.register(FakeLogSource([rec]))
    monkeypatch.setattr("logopsy.cli._registry", lambda: reg)
    monkeypatch.setattr("logopsy.cli.webbrowser.open", lambda url: None)

    out = tmp_path / "tx.html"
    res = runner.invoke(app, ["tx", "TX1", "--dashboard", "--no-open", "--out", str(out)])
    assert res.exit_code == 0, res.output
    body = out.read_text(encoding="utf-8")
    assert body.startswith("<!doctype html>") and "IBM API Gateway creds missing" in body


# ── Task 9: autopsy output modes + --dashboard ─────────────────────────────


def test_autopsy_default_is_text_not_json(tmp_path, monkeypatch):
    # Point autopsy at a report with no configured sources; assert text, not raw JSON.
    from logopsy.models import AutopsyReport, AutopsyCluster

    report = AutopsyReport(generatedAt="2026-06-30T16:04:11Z", clusterCount=1,
                           clusters=[AutopsyCluster(method="POST", url="/x", status=500, txId="TXA")])
    monkeypatch.setattr("logopsy.cli.find_autopsy_dir", lambda: tmp_path)
    monkeypatch.setattr("logopsy.autopsy.load_report", lambda d: report)
    from logopsy.sources.base import SourceRegistry
    monkeypatch.setattr("logopsy.cli._registry", lambda: SourceRegistry())

    res = runner.invoke(app, ["autopsy"])
    assert res.exit_code == 0, res.output
    assert not res.output.lstrip().startswith("{")     # bug fixed: not raw JSON by default
    assert "/x" in res.output


def test_autopsy_dashboard_writes_html(tmp_path, monkeypatch):
    from logopsy.models import AutopsyReport, AutopsyCluster

    report = AutopsyReport(generatedAt="2026-06-30T16:04:11Z", clusterCount=1,
                           clusters=[AutopsyCluster(method="POST", url="/orders/submit", status=500, txId="TXA")])
    monkeypatch.setattr("logopsy.cli.find_autopsy_dir", lambda: tmp_path)
    monkeypatch.setattr("logopsy.autopsy.load_report", lambda d: report)
    from logopsy.sources.base import SourceRegistry
    monkeypatch.setattr("logopsy.cli._registry", lambda: SourceRegistry())
    monkeypatch.setattr("logopsy.cli.webbrowser.open", lambda url: None)

    out = tmp_path / "a.html"
    res = runner.invoke(app, ["autopsy", "--dashboard", "--no-open", "--out", str(out)])
    assert res.exit_code == 0, res.output
    body = out.read_text(encoding="utf-8")
    assert body.startswith("<!doctype html>") and "/orders/submit" in body
