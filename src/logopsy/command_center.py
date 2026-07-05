"""Command center: one self-contained HTML page for the whole autopsy story.

Run-history ledger (one bar per snapshotted run), source health, and the latest
run's per-cluster triage cards. Pure functions, stdlib only, zero external
requests — same rules as ``render.py``, whose morgue design system this extends.
"""

from __future__ import annotations

from logopsy.models import AutopsyReport, CorrelationResult, SourceCapabilities
from logopsy.render import (
    _autopsy_cards,
    _esc,
    _masthead,
    _page,
    _sources_strip,
)

# Extends the mock's palette: the ledger reads like an EKG history — runs with
# failure clusters spike blood, clean runs tick flat clinical.
_CC_CSS = """
  .ledger-wrap{margin-top:30px; border:1px solid var(--rule); background:var(--bone)}
  .ledger-hd{display:flex; justify-content:space-between; align-items:baseline;
    padding:12px 16px 8px; font-family:var(--mono); font-size:10.5px;
    letter-spacing:.14em; text-transform:uppercase; color:var(--muted)}
  svg.ledger{display:block; width:100%; height:150px; padding:0 16px 6px; box-sizing:border-box}
  .ledger .grid{stroke:var(--rule); stroke-width:1; stroke-dasharray:2 4}
  .bar rect{transition:opacity .12s}
  .bar.fail rect{fill:var(--blood)}
  .bar.clean rect{fill:var(--clinical)}
  .bar .beat:hover rect{opacity:.75}
  .bar-label{font-family:var(--mono); font-size:13px; font-weight:700; fill:var(--ink)}
  .ledger-ax{display:flex; justify-content:space-between; padding:0 16px 12px;
    font-family:var(--mono); font-size:10.5px; color:var(--muted)}

  .runs{margin-top:0; border:1px solid var(--rule); border-top:none; background:var(--panel2)}
  .run-row{display:flex; gap:18px; align-items:baseline; padding:8px 16px;
    border-top:1px solid var(--rule); font-family:var(--mono); font-size:12px; color:var(--muted); flex-wrap:wrap}
  .run-row:first-child{border-top:none}
  .run-row b{color:var(--ink); font-weight:600}
  .run-row .n-fail{color:var(--blood); font-weight:700}
  .run-row .n-clean{color:var(--clinical); font-weight:700}
  .run-row .latest-tag{margin-left:auto; text-transform:uppercase; letter-spacing:.14em;
    font-size:10px; border:1px solid var(--clinical); color:var(--clinical); padding:2px 7px}

  .empty{margin-top:30px; border:1.5px dashed var(--rule); background:var(--bone);
    padding:36px 24px; text-align:center}
  .empty .lab{display:block; margin-bottom:10px}
  .empty p{font-family:var(--mono); font-size:13.5px; color:var(--ink); margin:0}
  .empty code{background:var(--codebg); padding:2px 6px; border-radius:2px}

  .section-lab{margin:34px 0 0; font-family:var(--mono); text-transform:uppercase;
    letter-spacing:.18em; font-size:11px; color:var(--muted)}
"""

_LEDGER_MAX_BARS = 50
_TABLE_ROWS = 15


def _ledger_svg(history: list[AutopsyReport]) -> str:
    """One bar per run, oldest→newest. Height = failure clusters; 0 = flat tick."""
    runs = list(reversed(history[:_LEDGER_MAX_BARS]))  # oldest first, left→right
    n = len(runs)
    if n == 0:
        return ""
    peak = max((r.clusterCount for r in runs), default=0) or 1
    slot = 1000 / n
    width = min(28.0, max(8.0, slot - 6))
    top, base = 14, 118
    span = base - top
    bars = []
    for i, r in enumerate(runs):
        x = i * slot + (slot - width) / 2
        count = r.clusterCount
        clean = count == 0
        h = 4 if clean else max(6.0, span * count / peak)
        y = base - h
        mod = "clean" if clean else "fail"
        label = (
            f'<text class="bar-label" x="{x + width / 2:.1f}" y="{y - 6:.0f}" '
            f'text-anchor="middle">{count}</text>'
            if i == n - 1 else ""
        )
        bars.append(
            f'<g class="bar {mod}">{label}'
            f'<g class="beat" data-lv="{"info" if clean else "error"}" '
            f'data-ts="{_esc(r.generatedAt or "—")}" data-svc="autopsy run" '
            f'data-msg="{count} failure cluster{"" if count == 1 else "s"}">'
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="{h:.1f}" rx="3"></rect>'
            f"</g></g>"
        )
    return (
        '<svg class="ledger" viewBox="0 0 1000 130" preserveAspectRatio="none" '
        'aria-label="failure clusters per run">'
        f'<line class="grid" x1="0" y1="{top + span / 2:.0f}" x2="1000" y2="{top + span / 2:.0f}"></line>'
        f'<line class="grid" x1="0" y1="{base}" x2="1000" y2="{base}"></line>'
        + "".join(bars)
        + "</svg>"
    )


def _run_rows(history: list[AutopsyReport]) -> str:
    rows = []
    for i, r in enumerate(history[:_TABLE_ROWS]):
        n = r.clusterCount
        cls = "n-clean" if n == 0 else "n-fail"
        tag = '<span class="latest-tag">latest</span>' if i == 0 else ""
        rows.append(
            f'<div class="run-row"><b>{_esc(r.generatedAt or "—")}</b>'
            f'<span><span class="{cls}">{n}</span> failure cluster{"" if n == 1 else "s"}</span>'
            f"<span>window {_esc(r.sinceMinutes or 15)}m</span>{tag}</div>"
        )
    return "".join(rows)


def _ledger_section(history: list[AutopsyReport]) -> str:
    if not history:
        return ""
    return (
        '<section class="ledger-wrap">'
        '<div class="ledger-hd"><span>run history — failure clusters per run</span>'
        f"<span>{len(history)} runs on record</span></div>"
        + _ledger_svg(history)
        + '<div class="ledger-ax">'
        f"<span>{_esc(history[-1].generatedAt or '—')}</span>"
        f"<span>{_esc(history[0].generatedAt or '—')}</span></div>"
        f'</section><section class="runs">{_run_rows(history)}</section>'
    )


_EMPTY = """
  <section class="empty">
    <span class="lab">no autopsy on file</span>
    <p>Run <code>node .claude/hooks/autopsy-run.js</code> after a test run,
    then reopen this command center.</p>
  </section>"""


def render_command_center(
    report: AutopsyReport | None,
    correlations: list[CorrelationResult | None],
    history: list[AutopsyReport],
    *,
    sources: list[SourceCapabilities],
) -> str:
    """Render the command center page. ``report`` is the latest run (None when
    the spine has never produced one); ``history`` is newest-first."""
    if report is None:
        masthead = _masthead(
            title="Command center · awaiting first autopsy",
            generated="—", window_min="—",
            vitals=[("runs", "0", False), ("clusters", "0", False)],
        )
        body = _sources_strip(sources) + _EMPTY
        return _page(title="logopsy — command center", masthead=masthead,
                     body=body, extra_css=_CC_CSS)

    cards, failed, all_services = _autopsy_cards(report, correlations)
    masthead = _masthead(
        title="Command center · run history and latest triage",
        generated=report.generatedAt or "—",
        window_min=f"{report.sinceMinutes or 15}m",
        vitals=[
            ("runs", str(len(history)), False),
            ("clusters", str(len(report.clusters)), True),
            ("failed", str(failed), True),
            ("services", str(len(all_services)), False),
        ],
    )
    latest = (
        '<h2 class="section-lab">latest run — triage</h2>'
        f'<main class="cases">{"".join(cards)}</main>'
        if cards else (
            '<section class="empty"><span class="lab">latest run is clean</span>'
            "<p>No failure clusters in the latest autopsy — nothing to triage.</p></section>"
        )
    )
    body = _sources_strip(sources) + _ledger_section(history) + latest
    return _page(title="logopsy — command center", masthead=masthead,
                 body=body, extra_css=_CC_CSS)
