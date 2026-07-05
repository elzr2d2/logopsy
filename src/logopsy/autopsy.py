"""Reader for the Node autopsy spine's artifacts.

logopsy does not re-run Playwright or re-walk ``test-results/`` — that remains
the job of ``autopsy-run.js``. logopsy *consumes* its output
(``.claude/autopsy/last-autopsy.json`` and the per-cluster ``logs/`` JSON) and
re-enriches it through the generic source layer, so the same correlation works
no matter which backend is configured.
"""

from __future__ import annotations

import json
from pathlib import Path

from logopsy.models import AutopsyReport


class AutopsyArtifactsMissing(FileNotFoundError):
    """Raised when the expected last-autopsy.json is not present."""


def load_report(autopsy_dir: Path) -> AutopsyReport:
    """Load and validate ``<autopsy_dir>/last-autopsy.json`` into an AutopsyReport."""
    path = autopsy_dir / "last-autopsy.json"
    if not path.is_file():
        raise AutopsyArtifactsMissing(
            f"{path} not found — run `node .claude/hooks/autopsy-run.js` first"
        )
    data = json.loads(path.read_text(encoding="utf-8"))
    return AutopsyReport.model_validate(data)


def list_cluster_logs(autopsy_dir: Path) -> list[Path]:
    """All per-cluster JSON files under ``logs/YYYY-MM-DD/``, oldest first."""
    logs_dir = autopsy_dir / "logs"
    if not logs_dir.is_dir():
        return []
    out: list[Path] = []
    for day in sorted(p for p in logs_dir.iterdir() if p.is_dir()):
        out.extend(sorted(day.glob("*.json")))
    return out
