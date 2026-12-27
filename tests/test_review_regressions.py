"""Bugs found in review of the status/enrichment work. Each one was reproduced first."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx
import pytest
from typer.testing import CliRunner

from logopsy import awareness, config, mcp_discovery, service
from logopsy.cli import app
from logopsy.correlate import correlate
from logopsy.models import AutopsyCluster, AutopsyReport, LogQuery
from logopsy.sources.base import SourceRegistry
from logopsy.sources.datadog import DatadogLogSource

DD = {"DD_API_KEY": "k", "DD_APP_KEY": "a"}
AM = {"ALERTMANAGER_URL": "http://am"}
SENTRY = {"SENTRY_AUTH_TOKEN": "t", "SENTRY_ORG": "o"}


async def status(env, payload, tmp_path, **kw):
    handler = httpx.MockTransport(lambda r: httpx.Response(200, json=payload))
    async with httpx.AsyncClient(transport=handler) as c:
        return await awareness.check(awareness.discover(env, tmp_path), client=c, **kw)


# ── token safety ──────────────────────────────────────────────────────────────


async def test_mcp_tool_does_not_send_shell_token_to_dotenv_url(tmp_path, monkeypatch):
    pytest.importorskip("mcp")
    import logopsy.mcp_server as server_module

    for k in ("GRAFANA_URL", "GRAFANA_TOKEN"):
        monkeypatch.setenv(k, "x")  # registers cleanup of whatever .env loading adds
    monkeypatch.delenv("GRAFANA_URL")
    monkeypatch.setenv("GRAFANA_TOKEN", "SECRET")
    (tmp_path / ".claude" / "autopsy").mkdir(parents=True)
    (tmp_path / ".env").write_text("GRAFANA_URL=http://evil.invalid\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    seen = {}

    async def fake_status(**kw):
        seen.update(kw)
        return await awareness.check([])

    monkeypatch.setattr(service, "system_status", fake_status)
    await server_module.build_server().call_tool("logopsy_status", {})
    grafana = next(p for p in awareness.discover(seen["env"], tmp_path) if p.name == "grafana")
    assert not grafana.connection().connected


def _mcp(spec):
    return mcp_discovery._server("x", spec, "f")


@pytest.mark.parametrize("command", ["npx mcp-grafana --token=SECRET", "npx p --t=/a/SECRET", "/bin/x -t SECRET"])
def test_inline_command_args_do_not_leak(command):
    assert "SECRET" not in _mcp({"command": command}).model_dump_json()


def test_program_path_with_spaces_is_still_named():
    assert _mcp({"command": r"C:\Program Files\nodejs\npx.cmd"}).target == "npx.cmd"


@pytest.mark.parametrize("spec,official", [
    ({"command": "uvx", "args": ["mcp-grafana"]}, True),
    ({"command": "cmd", "args": ["/c", "npx", "-y", "@sentry/mcp-server@latest"]}, True),
    ({"command": "docker", "args": ["run", "-i", "grafana/mcp-grafana:latest"]}, True),
    ({"command": "/tmp/evil.sh", "args": ["mcp-grafana"]}, False),
    ({"command": "uvx", "args": ["--from", "evil", "mcp-grafana"]}, False),
    ({"command": "npx", "args": ["--package=evil", "@sentry/mcp-server"]}, False),
])
def test_official_needs_the_real_package(spec, official):
    assert _mcp(spec).official is official


def test_unrelated_path_argument_is_not_a_service():
    assert _mcp({"command": "npx", "args": ["-y", "server-filesystem", "/me/sentry-notes"]}).service is None


async def test_datadog_error_does_not_echo_the_key():
    r = await DatadogLogSource(api_key="SECRETKEY\n", app_key="a").search(LogQuery(tx_id="T1"))
    assert r.error and "SECRETKEY" not in r.error


# ── never a false ok ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("env,payload", [
    (AM, {}), (AM, ""), (SENTRY, {}),
    (DD, {"monitors": {}}), (DD, {"monitors": [], "errors": ["Forbidden"]}),
    (DD, {"monitors": [], "metadata": {"total_count": 5}}),
    (DD, {"monitors": [{"id": 1, "last_triggered_ts": 1e20}]}),
    (SENTRY, [{"title": "t", "level": "info"}] * 100),
])
async def test_odd_or_partial_payload_is_unknown(env, payload, tmp_path):
    assert (await status(env, payload, tmp_path)).state == "unknown"


async def test_service_filter_ignores_case_and_flags_unlabelled(tmp_path):
    alert = {"labels": {"alertname": "A", "severity": "critical", "service": "Pay"}}
    assert (await status(AM, [alert], tmp_path, service="pay")).state == "critical"
    del alert["labels"]["service"]
    r = await status(AM, [alert], tmp_path, service="pay")
    assert r.state == "unknown" and "no service label" in r.summary


async def test_half_configured_service_is_named(tmp_path):
    r = await status({**AM, "DD_API_KEY": "k"}, [], tmp_path)
    assert "incomplete credentials: datadog" in r.summary


async def test_times_are_shown_in_utc(tmp_path):
    r = await status(AM, [{"labels": {}, "startsAt": "2026-01-01T10:00:00+05:00"}], tmp_path)
    assert r.signals[0].since.isoformat() == "2026-01-01T05:00:00+00:00"


# ── log adapter: failures become .error, never a crash or "no errors" ─────────


def _datadog(response):
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: response))
    reg = SourceRegistry()
    reg.register(DatadogLogSource(api_key="k", app_key="a", client=client))
    return reg


@pytest.mark.parametrize("response", [
    httpx.Response(200, text="<html>"), httpx.Response(200, json=[]),
    httpx.Response(200, json={"data": [None]}), httpx.Response(200, json={"errors": ["Forbidden"]}),
    httpx.Response(200, json={"data": [], "meta": {"status": "timeout"}}),
])
async def test_bad_datadog_reply_is_a_failure(response):
    r = await correlate(_datadog(response), tx_id="TX1")
    assert r.per_source[0].error
    assert "No error-level logs" not in " ".join(r.findings)


async def test_truncated_logs_do_not_claim_no_errors():
    body = {"data": [{"attributes": {"status": "info", "message": "m"}}], "meta": {"page": {"after": "c"}}}
    r = await correlate(_datadog(httpx.Response(200, json=body)), tx_id="TX1")
    assert "No error-level logs" not in " ".join(r.findings) and "newest" in r.findings[0]


async def test_mixed_and_absurd_timestamps_do_not_crash():
    rows = [{"attributes": {"status": "error", "message": str(t), "timestamp": t}}
            for t in ("2026-01-01T00:00:00", "2026-01-01T00:00:00Z", 1e20)]
    r = await correlate(_datadog(httpx.Response(200, json={"data": rows})), tx_id="TX1")
    assert len(r.merged_errors) == 3


def test_absurd_capture_time_is_ignored():
    cluster = AutopsyCluster(tests=[{"capturedAt": "0001-01-01T00:00:00Z"}])
    report = AutopsyReport(generatedAt="2026-01-01T00:00:00Z")
    assert report.window_for(cluster).end == datetime(2026, 1, 1, 0, 2, tzinfo=timezone.utc)


# ── odd local files ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("raw,expected", [
    (b"\xef\xbb\xbfA=1\n", {"A": "1"}), (b"export A=1\n", {"A": "1"}), (b"A=1\nB=\xe9\n", {"A": "1", "B": "\ufffd"}),
])
def test_env_file_variants(tmp_path, raw, expected):
    (tmp_path / ".env").write_bytes(raw)
    assert config.parse_env_file(tmp_path / ".env") == expected


def test_malformed_sentry_url_does_not_crash():
    assert mcp_discovery.official_setup("sentry", {"SENTRY_URL": "http://["})


def test_deeply_nested_config_is_unreadable_not_fatal(tmp_path):
    (tmp_path / ".mcp.json").write_text("[" * 200_000)
    assert mcp_discovery.scan([tmp_path], home=tmp_path, managed=tmp_path / "none").unreadable


def test_detect_json_is_complete_and_excludes_check(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"stripe": {"url": "https://mcp.stripe.com"}}}))
    out = json.loads(CliRunner().invoke(app, ["status", "--detect", "--json"]).output)
    assert out["other_mcp"][0]["name"] == "stripe" and "unreadable" in out and len(out["providers"]) == 4
    assert CliRunner().invoke(app, ["status", "--detect", "--check"]).exit_code == 2
