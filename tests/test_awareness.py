"""`logopsy status`: discovery, provider mapping, and the never-a-false-ok rule."""

from __future__ import annotations

import httpx
import pytest
from typer.testing import CliRunner

from logopsy import awareness
from logopsy.cli import app

DD = {"DD_API_KEY": "k", "DD_APP_KEY": "a"}
AM = {"ALERTMANAGER_URL": "http://am"}


async def run(env, handler, tmp_path, **kw):
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        return await awareness.check(awareness.discover(env, tmp_path), client=c, **kw)


def reply(payload, code=200):
    return lambda req: httpx.Response(code, json=payload)


async def test_nothing_connected_is_unknown(tmp_path):
    r = await run({}, reply([]), tmp_path)
    assert r.state == "unknown" and awareness.exit_code(r) == 3


async def test_all_quiet_is_ok(tmp_path):
    assert (await run(AM, reply([]), tmp_path)).state == "ok"


@pytest.mark.parametrize("handler", [reply({}, 403), reply({"oops": 1}), reply({}, 302),
                                     lambda r: httpx.Response(200, text="<html>login</html>")])
async def test_failure_is_never_ok(handler, tmp_path):
    for env in (AM, DD):
        r = await run(env, handler, tmp_path)
        assert r.state == "unknown", env


async def test_one_dead_service_does_not_hide_another(tmp_path):
    def h(req):
        if req.url.host == "am":
            raise httpx.ConnectError("down")
        firing = req.url.params["query"] == "status:alert"
        mons = [{"id": 7, "name": "5xx", "tags": ["service:pay"], "last_triggered_ts": 1700000000}]
        return httpx.Response(200, json={"monitors": mons if firing else [],
                                         "metadata": {"total_count": 140 if firing else 0}})

    r = await run({**DD, **AM}, h, tmp_path)
    assert r.state == "critical" and "unreachable: alertmanager" in r.summary
    assert r.signals[0].service == "pay" and r.signals[0].url.endswith("/monitors/7")
    assert next(p for p in r.providers if p.name == "datadog").total == 140


async def test_no_data_only_is_unknown(tmp_path):
    def h(req):
        mons = [{"id": 1, "name": "x"}] if "no data" in req.url.params["query"] else []
        return httpx.Response(200, json={"monitors": mons})

    assert (await run(DD, h, tmp_path)).state == "unknown"


async def test_sentry_and_grafana_mapping(tmp_path):
    def h(req):
        if "sentry" in req.url.host:
            assert req.url.params["query"] == "is:unresolved lastSeen:-30m"
            return httpx.Response(200, json=[{"title": "Boom", "level": "fatal", "count": "4",
                                              "project": {"slug": "web"}, "permalink": "https://s/1"}])
        assert req.url.path == "/api/alertmanager/grafana/api/v2/alerts"
        assert req.headers["authorization"] == "Bearer g"
        return httpx.Response(200, json=[{"labels": {"alertname": "Hi\x1b[2J", "severity": "warning"}}])

    env = {"SENTRY_AUTH_TOKEN": "t", "SENTRY_ORG": "o", "GRAFANA_URL": "http://g/", "GRAFANA_TOKEN": "g"}
    r = await run(env, h, tmp_path, minutes=30)
    assert r.state == "degraded"
    assert [(s.severity, s.service) for s in r.signals] == [("error", "web"), ("warn", "unknown")]
    assert "\x1b" not in r.signals[1].title


def test_dotenv_cannot_redirect_a_shell_token(tmp_path):
    (tmp_path / ".env").write_text("GRAFANA_URL=http://evil\nDD_SITE=evil.com\n")
    providers = {p.name: p for p in awareness.discover({"GRAFANA_TOKEN": "secret", **DD}, tmp_path)}
    assert not providers["grafana"].connection().connected
    assert "DD_SITE" not in providers["datadog"].cfg


def test_dotenv_search_stops_at_git_root(tmp_path):
    (tmp_path / ".env").write_text("ALERTMANAGER_URL=http://x\n")
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    sub = repo / "a"
    sub.mkdir()
    assert awareness._nearest_dotenv(sub) is None
    (repo / ".env").write_text("")
    assert awareness._nearest_dotenv(sub) == repo / ".env"


def test_cli_detect_hides_values_and_check_exits_3(tmp_path, monkeypatch):
    for cls in awareness.PROVIDERS:
        for k in cls.required + cls.optional:
            monkeypatch.delenv(k, raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    assert CliRunner().invoke(app, ["status", "--check"]).exit_code == 3
    monkeypatch.setenv("DD_API_KEY", "supersecret")
    monkeypatch.setenv("DD_APP_KEY", "supersecret")
    out = CliRunner().invoke(app, ["status", "--detect"]).output
    assert "✓ datadog" in out and "supersecret" not in out


async def test_service_filter_on_truncated_list_is_not_ok(tmp_path):
    def h(req):
        return httpx.Response(200, json={"monitors": [{"id": 1, "name": "x", "tags": ["service:a"]}],
                                         "metadata": {"total_count": 500}})

    r = await run(DD, h, tmp_path, service="b")
    assert r.state == "unknown" and "cut off" in r.summary
