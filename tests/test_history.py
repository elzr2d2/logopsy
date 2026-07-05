"""History snapshots: logopsy-owned persistence of autopsy artifacts.

The Node spine overwrites last-autopsy.json every run; logopsy snapshots each
distinct report into .claude/autopsy/history/ so the command center can show
run history without any spine changes.
"""

from __future__ import annotations

import json

from logopsy.history import HISTORY_CAP, load_history, snapshot_report
from logopsy.models import AutopsyReport


def _report(generated_at: str, clusters: int = 1) -> AutopsyReport:
    return AutopsyReport(generatedAt=generated_at, clusterCount=clusters)


def test_snapshot_writes_report_into_history_dir(tmp_path):
    report = _report("2026-06-30T12:00:00.000Z")
    path = snapshot_report(tmp_path, report)
    assert path is not None
    assert path.parent == tmp_path / "history"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert AutopsyReport.model_validate(data) == report


def test_snapshot_same_generated_at_is_deduped(tmp_path):
    report = _report("2026-06-30T12:00:00.000Z")
    first = snapshot_report(tmp_path, report)
    second = snapshot_report(tmp_path, report)
    assert first == second
    assert len(list((tmp_path / "history").glob("*.json"))) == 1


def test_snapshot_without_generated_at_is_skipped(tmp_path):
    assert snapshot_report(tmp_path, AutopsyReport()) is None
    assert not (tmp_path / "history").exists()


def test_snapshot_prunes_beyond_cap(tmp_path):
    for i in range(HISTORY_CAP + 5):
        snapshot_report(tmp_path, _report(f"2026-06-30T12:{i:02d}:00.000Z"))
    files = list((tmp_path / "history").glob("*.json"))
    assert len(files) == HISTORY_CAP
    # oldest pruned, newest kept
    history = load_history(tmp_path)
    assert history[0].generatedAt == f"2026-06-30T12:{HISTORY_CAP + 4:02d}:00.000Z"


def test_load_history_returns_newest_first(tmp_path):
    snapshot_report(tmp_path, _report("2026-06-30T10:00:00.000Z"))
    snapshot_report(tmp_path, _report("2026-06-30T12:00:00.000Z"))
    snapshot_report(tmp_path, _report("2026-06-30T11:00:00.000Z"))
    history = load_history(tmp_path)
    assert [r.generatedAt for r in history] == [
        "2026-06-30T12:00:00.000Z",
        "2026-06-30T11:00:00.000Z",
        "2026-06-30T10:00:00.000Z",
    ]


def test_load_history_empty_when_no_dir(tmp_path):
    assert load_history(tmp_path) == []


def test_load_history_skips_corrupt_files(tmp_path):
    snapshot_report(tmp_path, _report("2026-06-30T12:00:00.000Z"))
    (tmp_path / "history" / "garbage.json").write_text("{not json", encoding="utf-8")
    history = load_history(tmp_path)
    assert len(history) == 1


async def test_autopsy_summary_snapshots_history(tmp_path, registry_with_fake):
    registry, _ = registry_with_fake
    artifact = {
        "generatedAt": "2026-06-30T12:00:00.000Z",
        "clusterCount": 1,
        "clusters": [{"txId": "TX1", "method": "POST", "status": 403, "url": "/x"}],
    }
    (tmp_path / "last-autopsy.json").write_text(json.dumps(artifact), encoding="utf-8")

    from logopsy import service

    await service.autopsy_summary(registry, autopsy_dir=tmp_path)
    history = load_history(tmp_path)
    assert len(history) == 1
    assert history[0].generatedAt == "2026-06-30T12:00:00.000Z"
