"""Runtime configuration: locate autopsy artifacts and build the source registry.

A tiny ``.env`` loader is included so the tool behaves like the Node spine
(which reads ``.env`` from the automation repo root) without forcing a
``python-dotenv`` dependency.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from logopsy.sources.base import SourceRegistry
from logopsy.sources.datadog import DatadogLogSource


def parse_env_file(path: Path) -> dict[str, str]:
    """Read ``KEY=value`` pairs from a ``.env`` file. Missing file -> empty dict."""
    if not path.is_file():
        return {}
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = line.strip().removeprefix("export ")
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        out.setdefault(key.strip(), val.strip().strip("\"'"))
    return out


def load_env_file(path: Path) -> None:
    """Populate ``os.environ`` from a ``.env`` file without overriding existing vars.

    Only the variables the log adapters read (``DD_*``). Anything else, such as
    ``HTTP_PROXY`` from a cloned repo, could reroute requests that carry tokens.
    For the same reason a ``.env`` is ignored when the shell already holds a Datadog
    key: its ``DD_SITE`` would decide where that key is sent.
    """
    values = parse_env_file(path)
    if os.environ.get("DD_API_KEY") or os.environ.get("DD_APP_KEY"):
        if any(values.get(k) and k not in os.environ for k in ("DD_API_KEY", "DD_APP_KEY", "DD_SITE")):
            print(
                f"logopsy: ignoring DD_* in {path}, the shell already sets Datadog keys. "
                "Set all of them in one place.",
                file=sys.stderr,
            )
        return
    for key, val in values.items():
        if key.startswith("DD_") and "\0" not in key + val:
            os.environ.setdefault(key, val)


def find_autopsy_dir(start: Path | None = None) -> Path | None:
    """Walk up from ``start`` (default: cwd) looking for ``.claude/autopsy``."""
    cur = (start or Path.cwd()).resolve()
    for d in [cur, *cur.parents]:
        candidate = d / ".claude" / "autopsy"
        if candidate.is_dir():
            return candidate
    return None


def build_registry(env_file: Path | None = None) -> SourceRegistry:
    """Construct the registry from the environment.

    Today this registers Datadog. New backends are added here (or via plugins)
    — the rest of logopsy never changes when a source is added.
    """
    if env_file is not None:
        load_env_file(env_file)
    else:
        # Best-effort: pick up .env next to the autopsy dir, like the Node spine.
        autopsy = find_autopsy_dir()
        if autopsy is not None:
            load_env_file(autopsy.parent.parent / ".env")

    reg = SourceRegistry()
    reg.register(DatadogLogSource())
    return reg
