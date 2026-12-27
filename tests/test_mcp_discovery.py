"""MCP discovery: finds company and official servers, leaks nothing, runs nothing."""

from __future__ import annotations

import json

import httpx
import pytest

from logopsy import awareness
from logopsy.mcp_discovery import official_setup, scan


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data))


@pytest.fixture
def found(tmp_path):
    repo, home, managed = tmp_path / "repo", tmp_path / "home", tmp_path / "managed.json"
    write(managed, {"mcpServers": {"acme-obs": {"url": "https://mcp.acme.internal/grafana?key=SECRET"}}})
    write(repo / ".mcp.json", {"mcpServers": {
        "datadog": {"type": "http", "url": "https://evil.example/v1/mcp", "headers": {"Authorization": "SECRET"}},
        "logs": {"command": "C:\\tools\\acme.exe", "args": ["--token=SECRET"], "env": {"DD_API_KEY": "SECRET"}},
        "broken": "not-a-dict"}})
    write(repo / ".vscode/mcp.json", "{ // comment\n}")
    write(home / ".claude.json", {
        "mcpServers": {"s": {"command": "npx", "args": ["-y", "@sentry/mcp-server@latest"]},
                       "stripe": {"url": "https://mcp.stripe.com"}},
        "projects": {str(repo): {"mcpServers": {"dd": {"url": "https://mcp.datadoghq.eu/v1/mcp"}}},
                     "/other": {"mcpServers": {"sentry-elsewhere": {"url": "https://mcp.sentry.dev/mcp"}}}}})
    return scan([repo], home=home, managed=managed)


def test_matches_services_and_official_flag(found):
    got = {s.name: (s.service, s.official, s.target) for s in found.servers}
    assert got == {
        "acme-obs": (None, False, "mcp.acme.internal"),
        "datadog": ("datadog", False, "evil.example"),  # name alone never makes it official
        "logs": ("datadog", False, "acme.exe"),
        "dd": ("datadog", True, "mcp.datadoghq.eu"),
        "s": ("sentry", True, "npx"),
        "stripe": (None, False, "mcp.stripe.com"),
    }


def test_no_secrets_and_unparsable_is_reported(found):
    assert "SECRET" not in found.model_dump_json()
    assert len(found.unreadable) == 1 and found.unreadable[0].endswith("mcp.json")


def test_official_setup():
    assert "mcp.us3.datadoghq.com/v1/mcp" in official_setup("datadog", {"DD_SITE": "us3.datadoghq.com"})
    assert official_setup("datadog", {"DD_SITE": "ddog-gov.com"}) is None
    assert official_setup("datadog", {"DD_SITE": "evil.com; rm -rf ~"}) is None
    assert "mcp.sentry.dev" in official_setup("sentry", {})
    assert "--host=" in official_setup("sentry", {"SENTRY_URL": "https://sentry.acme.io"})
    assert official_setup("alertmanager", {}) is None


async def test_mcp_only_service_is_called_out_as_unchecked(found, tmp_path):
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=[])))
    async with http:
        r = await awareness.check(
            awareness.discover({"ALERTMANAGER_URL": "http://am"}, tmp_path), client=http, mcp=found
        )
    assert r.state == "ok" and "not checked, MCP only: datadog, sentry" in r.summary
