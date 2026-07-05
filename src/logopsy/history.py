"""logopsy-owned run history.

The Node spine overwrites ``last-autopsy.json`` on every run. To give the
command center a timeline without touching the spine, logopsy snapshots each
distinct report into ``<autopsy_dir>/history/<generatedAt>.json`` whenever it
reads one. Dedupe key is ``generatedAt``; the directory is capped so it never
grows unbounded.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from logopsy.models import AutopsyReport

HISTORY_CAP = 50

_SAFE = re.compile(r"[^A-Za-z0-9._-]")


def _filename(generated_at: str) -> str:
    return _SAFE.sub("-", generated_at) + ".json"


def snapshot_report(autopsy_dir: Path, report: AutopsyReport) -> Path | None:
    """Persist ``report`` under ``history/``; no-op if already snapshotted.

    Returns the snapshot path, or None when the report carries no
    ``generatedAt`` (nothing to key on).
    """
    if not report.generatedAt:
        return None
    history_dir = autopsy_dir / "history"
    history_dir.mkdir(parents=True, exist_ok=True)
    path = history_dir / _filename(report.generatedAt)
    if not path.exists():
        path.write_text(report.model_dump_json(by_alias=True), encoding="utf-8")
        _prune(history_dir)
    return path


def load_history(autopsy_dir: Path, limit: int = HISTORY_CAP) -> list[AutopsyReport]:
    """All snapshotted reports, newest first. Corrupt files are skipped."""
    history_dir = autopsy_dir / "history"
    if not history_dir.is_dir():
        return []
    reports: list[AutopsyReport] = []
    for path in history_dir.glob("*.json"):
        try:
            reports.append(AutopsyReport.model_validate(json.loads(path.read_text(encoding="utf-8"))))
        except (ValueError, OSError):
            continue
    reports.sort(key=lambda r: r.generatedAt or "", reverse=True)
    return reports[:limit]


def _prune(history_dir: Path, cap: int = HISTORY_CAP) -> None:
    files = sorted(history_dir.glob("*.json"), key=lambda p: p.name)
    for stale in files[: max(0, len(files) - cap)]:
        stale.unlink(missing_ok=True)
