"""Command center: run-history ledger + latest-run triage in one HTML page."""

from __future__ import annotations

import json

from typer.testing import CliRunner

from logopsy.cli import app
from logopsy.command_center import render_command_center
from logopsy.models import AutopsyCluster, AutopsyReport

runner = CliRunner()


def _report(generated_at: str, clusters: int = 1) -> AutopsyReport:
    return AutopsyReport(
        generatedAt=generated_at,
        clusterCount=clusters,
        clusters=[
            AutopsyCluster(method="POST", url="/orders/submit", status=500, txId=f"TX{i}")
            for i in range(clusters)
        ],
    )


def test_render_command_center_contains_ledger_and_cards():
    latest = _report("2026-07-05T10:00:00.000Z", clusters=2)
    history = [latest, _report("2026-07-04T10:00:00.000Z", clusters=0)]
    html = render_command_center(latest, [None, None], history, sources=[])
    assert html.startswith("<!doctype html>")
    assert "run history" in html.lower()
    assert 'class="ledger"' in html          # the history chart
    assert "/orders/submit" in html          # latest-run triage cards
    assert "2026-07-04" in html               # older run appears in the ledger
    assert "command center" in html.lower()


def test_render_command_center_clean_run_renders_flatline_tick():
    latest = _report("2026-07-05T10:00:00.000Z", clusters=0)
    html = render_command_center(latest, [], [latest], sources=[])
    assert 'class="bar clean"' in html        # clean run = clinical tick, not blood bar
    assert "0 failure clusters" in html


def test_render_command_center_empty_state_invites_action():
    html = render_command_center(None, [], [], sources=[])
    assert "autopsy-run.js" in html           # empty state tells the user what to do


def test_dashboard_command_writes_html_and_snapshots(tmp_path, monkeypatch):
    artifact = {
        "generatedAt": "2026-07-05T10:00:00.000Z",
        "clusterCount": 1,
        "clusters": [{"txId": "TX1", "method": "POST", "status": 403, "url": "/x"}],
    }
    (tmp_path / "last-autopsy.json").write_text(json.dumps(artifact), encoding="utf-8")
    monkeypatch.setattr("logopsy.cli.find_autopsy_dir", lambda: tmp_path)
    from logopsy.sources.base import SourceRegistry
    monkeypatch.setattr("logopsy.cli._registry", lambda: SourceRegistry())
    monkeypatch.setattr("logopsy.cli.webbrowser.open", lambda url: None)

    out = tmp_path / "cc.html"
    res = runner.invoke(app, ["dashboard", "--no-open", "--out", str(out)])
    assert res.exit_code == 0, res.output
    body = out.read_text(encoding="utf-8")
    assert body.startswith("<!doctype html>") and "/x" in body
    # reading for the dashboard snapshots the run into history
    assert len(list((tmp_path / "history").glob("*.json"))) == 1


def test_dashboard_command_without_artifact_still_renders(tmp_path, monkeypatch):
    monkeypatch.setattr("logopsy.cli.find_autopsy_dir", lambda: tmp_path)
    from logopsy.sources.base import SourceRegistry
    monkeypatch.setattr("logopsy.cli._registry", lambda: SourceRegistry())
    monkeypatch.setattr("logopsy.cli.webbrowser.open", lambda url: None)

    out = tmp_path / "cc.html"
    res = runner.invoke(app, ["dashboard", "--no-open", "--out", str(out)])
    assert res.exit_code == 0, res.output
    assert "autopsy-run.js" in out.read_text(encoding="utf-8")
