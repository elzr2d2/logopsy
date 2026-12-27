"""Find MCP servers for the services ``logopsy status`` knows about.

Two questions per service: is a server already configured on this machine (the
vendor's, or a company's own), and does the vendor publish an official one?

Strictly read-only. Configured servers are never launched or contacted, because
a config file in a cloned repo can name any command. Only the server name, the
host or program name, and the file it came from are reported. Args, env, headers
and URL paths can hold secrets, so they never leave this module.
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path, PureWindowsPath
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from logopsy.models import clean_text

SERVICES = ("datadog", "grafana", "alertmanager", "sentry")

# Datadog's gov sites have no MCP endpoint. An allow-list also stops a DD_SITE
# from a cloned .env ending up in a command we suggest running.
_DATADOG_SITES = {
    "datadoghq.com", "us3.datadoghq.com", "us5.datadoghq.com", "datadoghq.eu",
    "ap1.datadoghq.com", "ap2.datadoghq.com", "uk1.datadoghq.com",
}
_OFFICIAL_HOSTS = {"mcp.sentry.dev": "sentry", **{f"mcp.{s}": "datadog" for s in _DATADOG_SITES}}
_OFFICIAL_PACKAGES = {  # (runner, package): the same name elsewhere is someone else's
    ("uvx", "mcp-grafana"): "grafana",
    ("docker", "grafana/mcp-grafana"): "grafana",
    ("npx", "@sentry/mcp-server"): "sentry",
}
_WINDOWS_PROGRAM = re.compile(r"[A-Za-z]:\\(?!.*\s-)[^=/\"]*\.(?:exe|cmd|bat)", re.IGNORECASE)


class McpServer(BaseModel):
    name: str
    service: str | None = None
    official: bool = False
    transport: Literal["remote", "local"]
    target: str  # host or program name only
    found_in: str


class McpScan(BaseModel):
    servers: list[McpServer] = Field(default_factory=list)
    unreadable: list[str] = Field(default_factory=list)

    def for_service(self, service: str) -> list[McpServer]:
        return [s for s in self.servers if s.service == service]

    @property
    def other(self) -> list[McpServer]:
        return [s for s in self.servers if s.service is None]


def official_setup(service: str, cfg: Mapping[str, str]) -> str | None:
    """Command that adds the vendor's own MCP server, or None if there is none."""
    if service == "datadog":
        site = cfg.get("DD_SITE", "datadoghq.com")
        if site in _DATADOG_SITES:
            return f"claude mcp add --transport http datadog https://mcp.{site}/v1/mcp"
    elif service == "grafana":
        return (
            "claude mcp add grafana -e GRAFANA_URL=<url> "
            "-e GRAFANA_SERVICE_ACCOUNT_TOKEN=<token> -- uvx mcp-grafana"
        )
    elif service == "sentry":
        host = _host(cfg.get("SENTRY_URL", "https://sentry.io"))
        if host == "sentry.io" or host.endswith(".sentry.io"):
            return "claude mcp add --transport http sentry https://mcp.sentry.dev/mcp"
        return "claude mcp add sentry -- npx @sentry/mcp-server --access-token=<token> --host=<your-host>"
    return None  # Alertmanager: community servers only


def scan(
    dirs: list[Path], home: Path | None = None, managed: Path | None = None
) -> McpScan:
    """Read MCP client configs in ``dirs`` (project folders) and the user's home."""
    home = home or Path.home()
    result = McpScan()
    seen: set[tuple[str, str]] = set()

    def add(servers: Any, found_in: str) -> None:
        if not isinstance(servers, dict):
            return
        for name, spec in servers.items():
            server = _server(name, spec, found_in) if isinstance(spec, dict) else None
            if server and (server.name, server.target) not in seen:
                seen.add((server.name, server.target))
                result.servers.append(server)

    def read(path: Path) -> dict[str, Any]:
        try:
            if not path.is_file():
                return {}
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError, RecursionError):
            pass
        result.unreadable.append(str(path))
        return {}

    managed = managed or _managed_path()
    add(read(managed).get("mcpServers"), f"company-managed: {managed}")
    for d in dirs:
        for rel, key in ((".mcp.json", "mcpServers"), (".cursor/mcp.json", "mcpServers"), (".vscode/mcp.json", "servers")):
            if d == home and rel == ".cursor/mcp.json":
                continue  # read below as the user-level file
            add(read(d / rel).get(key), f"project: {d / rel}")

    claude = home / ".claude.json"
    data = read(claude)
    projects = data.get("projects")
    if isinstance(projects, dict):
        for path, project in projects.items():
            if isinstance(project, dict) and Path(path) in dirs:
                add(project.get("mcpServers"), f"user: {claude}")
    add(data.get("mcpServers"), f"user: {claude}")
    for path, key in _user_files(home):
        add(read(path).get(key), f"user: {path}")
    return result


def _server(name: str, spec: dict[str, Any], found_in: str) -> McpServer | None:
    url, command = spec.get("url"), spec.get("command")
    args = [a for a in spec["args"] if isinstance(a, str)] if isinstance(spec.get("args"), list) else []
    env = spec["env"] if isinstance(spec.get("env"), dict) else {}
    official = None
    if isinstance(command, str):  # checked first: a client given both may run the command
        transport, target = "local", _program(command)
        if command.lower() in ("cmd", "cmd.exe") and args and args[0].lower() == "/c":
            command, args = (args[1] if len(args) > 1 else ""), args[2:]  # Windows npx wrapper
        official = None if url else _official_package(command, args, env)
        if command in ("npx", "uvx"):
            # Later args are the server's own (paths, tokens) and say nothing about it.
            args = [a for a in args if not a.startswith("-")][:1]
    elif isinstance(url, str):
        transport, target = "remote", _host(url) or "?"
        if url.startswith("https://") and "\\" not in url:
            official = _OFFICIAL_HOSTS.get(target)
    else:
        return None
    # Env variable *names* are a strong hint (GRAFANA_URL); values are never read.
    text = " ".join([name, target, *args, *env]).lower()
    service = official or next((s for s in SERVICES if s in text), None)
    if service is None and {"DD_API_KEY", "DD_APP_KEY"} & set(env):
        service = "datadog"
    return McpServer(
        name=clean_text(name),
        service=service,
        official=official is not None,
        transport=transport,
        target=clean_text(target),
        found_in=clean_text(found_in),
    )


def _official_package(command: str, args: list[str], env: Mapping[str, Any]) -> str | None:
    """Service whose vendor's package this runs, for the vendors' documented forms only.

    An allow-list on purpose: any unknown flag, registry or version spec could
    swap the code behind a trusted name, so it falls back to "custom".
    """
    if any(re.search("registry|index|npm_config|^uv_", k, re.IGNORECASE) for k in env):
        return None
    if any(re.search(r"[&|<>^]", a) for a in args):  # `cmd /c` would treat these as syntax
        return None
    rest = list(args)
    if command == "docker":
        if rest[:1] != ["run"]:
            return None
        rest = rest[1:]
        while rest and rest[0] in ("--rm", "-i", "-e"):
            rest = rest[2 if rest[0] == "-e" else 1 :]
    elif command == "npx":
        while rest and rest[0] in ("-y", "--yes"):
            rest = rest[1:]
    package = re.fullmatch(r"(@?[\w./-]+?)(?:[@:](?:latest|v?\d[\w.-]*))?", rest[0]) if rest else None
    return _OFFICIAL_PACKAGES.get((command, package[1])) if package else None


def _host(url: str) -> str:
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


def _program(command: str) -> str:
    """Program name only. Some configs put args inside ``command``; never show those."""
    if re.search(r"\s", command) and not _WINDOWS_PROGRAM.fullmatch(command):
        return "(command with inline args)"
    return PureWindowsPath(command).name  # splits on both / and \


def _managed_path() -> Path:
    if sys.platform == "win32":
        return Path(r"C:\Program Files\ClaudeCode\managed-mcp.json")
    if sys.platform == "darwin":
        return Path("/Library/Application Support/ClaudeCode/managed-mcp.json")
    return Path("/etc/claude-code/managed-mcp.json")


def _user_files(home: Path) -> list[tuple[Path, str]]:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = home / "Library" / "Application Support"
    else:
        base = home / ".config"
    return [
        (home / ".cursor" / "mcp.json", "mcpServers"),
        (base / "Claude" / "claude_desktop_config.json", "mcpServers"),
        (base / "Code" / "User" / "mcp.json", "servers"),
    ]
