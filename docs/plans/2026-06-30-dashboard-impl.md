# logopsy `--dashboard` Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Add a `--dashboard` flag to the `trace`, `tx`, and `autopsy` CLI commands that renders the correlation/autopsy result as a self-contained HTML report (dark "morgue" default) and opens it in the browser.

**Architecture:** New pure module `src/logopsy/render.py` turns existing models (`CorrelationResult`, `AutopsyReport`, `SourceCapabilities`) into an HTML string — stdlib only, no I/O. `cli.py` owns all side effects (correlate → render → write temp/`--out` → `webbrowser.open` unless `--no-open`). `service.py` and `mcp_server.py` are NOT touched (HARD rule: no HTML in the service layer).

**Tech Stack:** Python 3.10+, stdlib `html`/`webbrowser`/`tempfile`/`datetime`, Typer CLI, pytest (`asyncio_mode=auto`), `typer.testing.CliRunner`.

---

## Context the executor must know

**This project is NOT a git repo.** There is no `git commit` step. Each task ends at a green test run — that green run IS the checkpoint. Do not run git.

**Run tests with:** `python -m pytest <path> -v` from `C:\Code\logopsy-mcp`. Config in `pyproject.toml` sets `asyncio_mode=auto` and `testpaths=["tests"]`.

**The locked visual design** lives in `docs/plans/dashboard-mock.html`. Its `<style>` block and the beat/toggle markup are the source of truth for all CSS and DOM structure. Open it to copy CSS verbatim where instructed. The mock targets the Artifact harness (which injects `<html><head><body>`); `render.py` instead emits a **complete standalone document** (`<!doctype html>…</html>`) because the output is a real file opened in a browser.

**Reality vs. the approved design doc (important deviation):**
- `service.autopsy_summary()` returns a **lossy plain `dict`** (endpoint, status, ids, `tests_affected`, and — only when `enrich=True` — `findings`+`services`). It drops the error timeline, deep-link, and per-source health the dashboard needs.
- Therefore the dashboard does **not** render that dict. Instead `cli.autopsy` (when `--dashboard`) loads the report and re-correlates each cluster itself, exactly like `autopsy_summary`'s enrich loop, but keeps the rich `CorrelationResult` objects and hands them to `render.py`. This keeps `service.py` untouched and render pure.

**Data → mock mapping (what is real):**
- Findings block ← `CorrelationResult.findings` (from `correlate.derive_findings`).
- Timeline beats ← `CorrelationResult.merged_errors`. These are **ERROR/CRITICAL only** (`LogSearchResult.from_records` filters to errors). So beats are error events only — the mock's info/warn beats were illustrative. Header reads `N events`. This is honest to the data; document it in a code comment.
- Services rollup ← `CorrelationResult.merged_services` (`{name: count}`).
- Deep-link ← first non-null `per_source[].deep_link`.
- Source-health strip ← `service.list_sources(registry)` → `list[SourceCapabilities]` (`name`, `configured`, `detail`).
- Autopsy card header (endpoint/status/ids/tests) ← `AutopsyCluster`.
- trace/tx have no HTTP status; their single card status is derived from whether errors exist.

---

### Task 1: Scaffold `render.py` — CSS constant, HTML escape, page shell

**Files:**
- Create: `src/logopsy/render.py`
- Create: `tests/test_render.py`

**Step 1: Write the failing test**

```python
# tests/test_render.py
"""Render layer: pure model -> HTML string. No browser, no I/O."""
from __future__ import annotations

from logopsy.render import _esc, _page


def test_esc_escapes_html_special_chars():
    assert _esc('<script>"a"&b') == "&lt;script&gt;&quot;a&quot;&amp;b"


def test_page_is_standalone_dark_document():
    html = _page(title="X", masthead="<h1>m</h1>", body="<main>b</main>")
    assert html.lstrip().startswith("<!doctype html>")
    assert "<title>X</title>" in html
    assert "</html>" in html.rstrip()
    # dark is the default palette: body carries no 'light' class
    assert 'class="light"' not in html
    assert "<main>b</main>" in html
```

**Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_render.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'logopsy.render'`

**Step 3: Write minimal implementation**

```python
# src/logopsy/render.py
"""Render correlation / autopsy results as a self-contained HTML report.

Pure functions only — no I/O, no correlation, no browser. ``cli.py`` owns those
side effects. Output is a complete standalone document (dark "morgue" palette by
default) safe to write to a file and open in a browser. Zero external requests.
"""
from __future__ import annotations

from html import escape as _html_escape

# Copy the ENTIRE contents of the <style>...</style> block from
# docs/plans/dashboard-mock.html verbatim between the triple-quotes below
# (CSS only — not the <style> tags). It already defaults to the dark palette
# (:root = dark, body.light = light override).
_CSS = """
/* >>> paste mock CSS here <<< */
"""


def _esc(s: object) -> str:
    """HTML-escape any value (None -> empty)."""
    return _html_escape(str(s), quote=True) if s is not None else ""


def _page(*, title: str, masthead: str, body: str) -> str:
    """Wrap rendered fragments in a complete standalone HTML document."""
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{_esc(title)}</title>\n<style>{_CSS}</style></head>\n"
        f'<body>\n<div class="wrap">\n{masthead}\n{body}\n</div>\n'
        '<div id="tip"></div>\n'
        f"<script>{_JS}</script>\n</body></html>\n"
    )


# Copy the contents of the <script>...</script> block from the mock verbatim
# (JS only). It wires beat tooltips and the light/dark toggle button.
_JS = """
/* >>> paste mock JS here <<< */
"""
```

**Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_render.py -v`
Expected: PASS (both tests). If `_page` references `_JS` before definition fails at import, move `_JS` above `_page`.

**Step 5: Checkpoint** — tests green. (No git in this repo.)

---

### Task 2: Flatline SVG builder — beats on a baseline from real errors

**Files:**
- Modify: `src/logopsy/render.py`
- Test: `tests/test_render.py`

**Step 1: Write the failing test**

```python
from datetime import datetime, timezone

from logopsy.models import LogLevel, LogRecord, TimeWindow
from logopsy.render import _flatline


def _err(ts_sec: int, msg: str, level=LogLevel.ERROR):
    return LogRecord(
        timestamp=datetime(2026, 6, 30, 16, 3, ts_sec, tzinfo=timezone.utc),
        service="svc", level=level, message=msg,
    )


def test_flatline_places_beats_on_baseline_with_level_class():
    win = TimeWindow(
        start=datetime(2026, 6, 30, 16, 3, 0, tzinfo=timezone.utc),
        end=datetime(2026, 6, 30, 16, 3, 10, tzinfo=timezone.utc),
    )
    svg = _flatline([_err(5, "boom")], win)
    assert "<svg" in svg and 'cy="27"' in svg          # beats sit on the flat baseline
    assert 'class="error"' in svg                        # level-colored
    assert 'data-msg="boom"' in svg


def test_flatline_escapes_message_in_data_attr():
    win = TimeWindow(
        start=datetime(2026, 6, 30, 16, 3, 0, tzinfo=timezone.utc),
        end=datetime(2026, 6, 30, 16, 3, 10, tzinfo=timezone.utc),
    )
    svg = _flatline([_err(5, '<x>"q"')], win)
    assert "<x>" not in svg and "&lt;x&gt;" in svg


def test_flatline_empty_returns_baseline_only():
    win = TimeWindow.last(15)
    svg = _flatline([], win)
    assert "<svg" in svg and "beat" not in svg
```

**Step 2: Run** `python -m pytest tests/test_render.py -k flatline -v` → FAIL (`_flatline` undefined).

**Step 3: Implement**

```python
from logopsy.models import LogLevel, LogRecord, TimeWindow


def _beat_x(ts, window: TimeWindow) -> float | None:
    """Map a timestamp to an x in [0,1000] across the window; None if no ts."""
    if ts is None:
        return None
    span = (window.end - window.start).total_seconds()
    if span <= 0:
        return 0.0
    frac = (ts - window.start).total_seconds() / span
    return max(0.0, min(1.0, frac)) * 1000.0


def _flatline(errors: list[LogRecord], window: TimeWindow) -> str:
    """Vital-signs timeline: a flat baseline with one beat per real error event.

    Beats are ERROR/CRITICAL records only (that is all merged_errors carries) —
    honest to the data, no synthetic waveform between events.
    """
    beats = []
    for e in errors:
        x = _beat_x(e.timestamp, window)
        if x is None:
            continue
        lv = e.level.value if e.level in (LogLevel.ERROR, LogLevel.CRITICAL) else "warn"
        cls = "error" if lv in ("error", "critical") else "warn"
        ts = e.timestamp.strftime("%H:%M:%S") if e.timestamp else "—"
        beats.append(
            f'<g class="beat" data-lv="{cls}" data-ts="{_esc(ts)}" '
            f'data-svc="{_esc(e.service)}" data-msg="{_esc(e.message)}">'
            f'<circle class="{cls}" cx="{x:.0f}" cy="27" r="5"></circle></g>'
        )
    return (
        '<svg class="flat" viewBox="0 0 1000 54" preserveAspectRatio="none" '
        'aria-label="error timeline">'
        '<line class="grid" x1="0" y1="27" x2="1000" y2="27"></line>'
        '<path class="base" d="M0 27 L1000 27" style="--len:1000"></path>'
        + "".join(beats)
        + "</svg>"
    )
```

**Step 4: Run** `python -m pytest tests/test_render.py -k flatline -v` → PASS.

**Step 5: Checkpoint** — green.

---

### Task 3: Findings, services rollup, and raw-evidence builders

**Files:** Modify `src/logopsy/render.py`; test `tests/test_render.py`.

**Step 1: Write the failing test**

```python
from logopsy.render import _findings_html, _rollup_html, _raw_evidence


def test_findings_html_renders_each_finding_and_escapes():
    out = _findings_html(["IBM creds missing", "<b>x</b>"])
    assert out.count('class="finding"') == 2
    assert "&lt;b&gt;x&lt;/b&gt;" in out


def test_rollup_html_lists_services_with_counts():
    out = _rollup_html({"api-gateway": 4, "svc-orders": 38})
    assert "api-gateway" in out and "(4)" in out and "(38)" in out


def test_raw_evidence_lists_lines_with_level_class_and_count():
    out = _raw_evidence([_err(5, "boom")])
    assert "<details" in out and "1 line" in out
    assert "lv-error" in out and "boom" in out


def test_raw_evidence_empty_returns_blank():
    assert _raw_evidence([]) == ""
```

**Step 2: Run** `python -m pytest tests/test_render.py -k "findings or rollup or evidence" -v` → FAIL.

**Step 3: Implement**

```python
def _findings_html(findings: list[str]) -> str:
    if not findings:
        return ""
    rows = "".join(f'<div class="finding"><div>{_esc(f)}</div></div>' for f in findings)
    return rows


def _rollup_html(services: dict[str, int]) -> str:
    if not services:
        return ""
    parts = [f"<b>{_esc(name)}</b> ({n})" for name, n in services.items()]
    inner = '<span class="sep">·</span>'.join(parts)
    return f'<div class="roll">services&nbsp; {inner}</div>'


def _raw_evidence(errors: list[LogRecord]) -> str:
    if not errors:
        return ""
    lines = []
    for e in errors:
        ts = e.timestamp.strftime("%H:%M:%S.%f")[:-3] if e.timestamp else "—"
        lv = e.level.value
        cls = "lv-error" if lv in ("error", "critical") else ("lv-warn" if lv == "warn" else "lv-info")
        lines.append(
            f'<span class="ln"><span class="t">{_esc(ts)}</span> '
            f'<span class="{cls}">{_esc(lv.upper())}</span> '
            f'<span class="s">{_esc(e.service)}</span> {_esc(e.message)}</span>'
        )
    n = len(errors)
    return (
        f'<details class="raw"><summary>raw evidence '
        f'<span class="ct">{n} line{"" if n == 1 else "s"}</span></summary>'
        f'<div class="log">{"".join(lines)}</div></details>'
    )
```

**Step 4: Run** → PASS. **Step 5: Checkpoint.**

---

### Task 4: Source-health strip + status badge + one card builder

**Files:** Modify `src/logopsy/render.py`; test `tests/test_render.py`.

**Step 1: Write the failing test**

```python
from logopsy.models import SourceCapabilities
from logopsy.render import _sources_strip, _status_class, _card


def test_status_class_maps_http_and_errors():
    assert _status_class(504, True) == ("warn", "s-critical", "Critical")
    assert _status_class(500, True) == ("failed", "s-failed", "Failed")
    assert _status_class(None, False) == ("warn", "s-critical", "Critical")
    assert _status_class(None, True) == ("failed", "s-failed", "Failed")


def test_sources_strip_marks_configured_and_unconfigured():
    caps = [
        SourceCapabilities(name="datadog", configured=True),
        SourceCapabilities(name="loki", configured=False, detail="no creds"),
    ]
    out = _sources_strip(caps)
    assert 'class="src on"' in out and "datadog" in out
    assert 'class="src off"' in out and "loki" in out and "no creds" in out


def test_card_renders_endpoint_status_findings_and_deeplink():
    html = _card(
        no="Cluster 01", endpoint_verb="POST", endpoint_path="/x",
        status_http="HTTP 500", status=500, has_errors=True,
        meta="id tx ABC · 3 tests affected",
        findings=["bad creds"], services={"svc": 4},
        errors=[], window=TimeWindow.last(15),
        tests_line="tests: a.spec", deep_link="https://dd/x",
    )
    assert "s-failed" in html and "POST" in html and "/x" in html
    assert "bad creds" in html
    assert 'href="https://dd/x"' in html
```

**Step 2: Run** `python -m pytest tests/test_render.py -k "status or sources_strip or card" -v` → FAIL.

**Step 3: Implement**

```python
from logopsy.models import SourceCapabilities


def _status_class(status: int | None, has_errors: bool) -> tuple[str, str, str]:
    """(case-modifier, badge-class, label). 504 -> Critical(amber); other failures -> Failed(red)."""
    if status == 504:
        return ("warn", "s-critical", "Critical")
    if status is not None and status >= 500:
        return ("failed", "s-failed", "Failed")
    if status is None:
        return ("failed", "s-failed", "Failed") if has_errors else ("warn", "s-critical", "Critical")
    return ("failed", "s-failed", "Failed") if has_errors else ("warn", "s-critical", "Critical")


def _sources_strip(caps: list[SourceCapabilities]) -> str:
    spans = []
    for c in caps:
        if c.configured:
            spans.append(f'<span class="src on">{_esc(c.name)}</span>')
        else:
            tail = f" — {_esc(c.detail)}" if c.detail else ""
            spans.append(f'<span class="src off">{_esc(c.name)}{tail}</span>')
    return (
        '<div class="sources"><span class="lab">evidence sources</span>'
        + "".join(spans)
        + "</div>"
    )


def _card(*, no: str, endpoint_verb: str, endpoint_path: str, status_http: str,
          status: int | None, has_errors: bool, meta: str, findings: list[str],
          services: dict[str, int], errors: list[LogRecord], window: TimeWindow,
          tests_line: str, deep_link: str | None) -> str:
    case_mod, badge, label = _status_class(status, has_errors)
    cause_mod = " failed" if case_mod == "failed" else ""
    deep = (
        f'<a class="dd" href="{_esc(deep_link)}">open evidence in datadog ↗</a>'
        if deep_link else ""
    )
    n_events = len([e for e in errors if e.timestamp is not None])
    return f"""
    <section class="case {case_mod}">
      <div class="case-hd">
        <div>
          <div class="case-no">{_esc(no)}</div>
          <p class="endpoint"><span class="verb">{_esc(endpoint_verb)}</span> {_esc(endpoint_path)}</p>
          <div class="meta">{_esc(meta)}</div>
        </div>
        <span class="status {badge}">{_esc(label)} <span class="http">{_esc(status_http)}</span></span>
      </div>
      <div class="body">
        <div class="cause{cause_mod}"><span class="lab">Root cause</span>{_findings_html(findings)}</div>
        {_rollup_html(services)}
        <div class="flat-wrap">
          <div class="flat-hd"><span>error timeline</span><span>{n_events} events</span></div>
          {_flatline(errors, window)}
        </div>
        {_raw_evidence(errors)}
        <div class="ev"><span class="tests">{_esc(tests_line)}</span>{deep}</div>
      </div>
    </section>"""
```

**Step 4: Run** → PASS. **Step 5: Checkpoint.**

---

### Task 5: `render_correlation` — public entry for trace/tx

**Files:** Modify `src/logopsy/render.py`; test `tests/test_render.py`.

**Step 1: Write the failing test**

```python
import pytest

from logopsy.correlate import correlate
from logopsy.models import TimeWindow
from logopsy.render import render_correlation


@pytest.mark.asyncio
async def test_render_correlation_is_standalone_html_with_findings(registry_with_fake):
    reg, _ = registry_with_fake
    result = await correlate(reg, tx_id="TX1", window=TimeWindow.last())
    caps = [s.capabilities() for s in reg.all()]
    html = render_correlation(result, sources=caps)
    assert html.lstrip().startswith("<!doctype html>")
    assert "IBM API Gateway creds missing" in html      # real finding
    assert "TX1" in html                                  # correlation id in meta
    assert 'href="https://fake.example/logs"' in html    # deep-link from fake source
    assert 'class="src on"' in html                       # source-health strip
```

**Step 2: Run** `python -m pytest tests/test_render.py -k render_correlation -v` → FAIL.

**Step 3: Implement**

```python
from logopsy.models import CorrelationResult


def _first_deep_link(result: CorrelationResult) -> str | None:
    for s in result.per_source:
        if s.deep_link:
            return s.deep_link
    return None


def _masthead(*, title: str, generated: str, window_min: str, vitals: list[tuple[str, str, bool]]) -> str:
    cells = "".join(
        f'<div class="vital"><span class="lab">{_esc(lab)}</span>'
        f'<span class="num{" bad" if bad else ""}">{_esc(val)}</span></div>'
        for lab, val, bad in vitals
    )
    return f"""
  <header class="masthead">
    <div class="masthead-top">
      <div class="mark">log<span>opsy</span></div>
      <div class="top-right">
        <span class="examined">generated <b>{_esc(generated)}</b> · window <b>{_esc(window_min)}</b></span>
        <button class="theme-btn" id="themeBtn" type="button" aria-pressed="false">light</button>
      </div>
    </div>
    <h1>{_esc(title)}</h1>
    <div class="vitals">{cells}</div>
  </header>"""


def render_correlation(result: CorrelationResult, *, sources: list[SourceCapabilities]) -> str:
    """Render a single correlation (trace/tx) as a one-card HTML report."""
    errors = result.merged_errors
    has_errors = bool(errors)
    win_min = f"{int((result.window.end - result.window.start).total_seconds() // 60)}m"
    generated = result.window.end.strftime("%Y-%m-%d %H:%M:%SZ")
    masthead = _masthead(
        title=f"Failure report · {result.id_kind} {result.correlation_id}",
        generated=generated, window_min=win_min,
        vitals=[
            ("errors", str(len(errors)), True),
            ("services", str(len(result.merged_services)), False),
            ("sources", str(len(result.per_source)), False),
        ],
    )
    card = _card(
        no="Correlation",
        endpoint_verb=result.id_kind, endpoint_path=str(result.correlation_id),
        status_http="", status=None, has_errors=has_errors,
        meta=f"{result.id_kind} {result.correlation_id} · {len(result.per_source)} sources queried",
        findings=result.findings, services=result.merged_services,
        errors=errors, window=result.window,
        tests_line="", deep_link=_first_deep_link(result),
    )
    body = _sources_strip(sources) + f'<main class="cases">{card}</main>'
    return _page(title="logopsy — failure report", masthead=masthead, body=body)
```

**Step 4: Run** → PASS (and re-run full file: `python -m pytest tests/test_render.py -v`). **Step 5: Checkpoint.**

---

### Task 6: `render_autopsy` — multi-cluster report

**Files:** Modify `src/logopsy/render.py`; test `tests/test_render.py`.

**Step 1: Write the failing test**

```python
from logopsy.models import AutopsyCluster, AutopsyReport, CorrelationResult
from logopsy.render import render_autopsy


def test_render_autopsy_renders_one_card_per_cluster():
    report = AutopsyReport(
        generatedAt="2026-06-30T16:04:11Z", clusterCount=2,
        clusters=[
            AutopsyCluster(method="POST", url="/orders/submit", status=500, txId="TXA"),
            AutopsyCluster(method="GET", url="/balance", status=504, traceId="TR1"),
        ],
    )
    # correlations aligned to clusters; None means "not enriched / no id"
    corrs = [
        CorrelationResult(correlation_id="TXA", id_kind="tx_id", window=TimeWindow.last(),
                          findings=["bad creds"], merged_services={"svc": 4}),
        None,
    ]
    html = render_autopsy(report, corrs, sources=[])
    assert html.count('class="case') == 2
    assert "/orders/submit" in html and "bad creds" in html
    assert "s-failed" in html and "s-critical" in html   # 500 -> failed, 504 -> critical
```

**Step 2: Run** `python -m pytest tests/test_render.py -k render_autopsy -v` → FAIL.

**Step 3: Implement**

```python
from logopsy.models import AutopsyReport


def render_autopsy(
    report: AutopsyReport,
    correlations: list[CorrelationResult | None],
    *,
    sources: list[SourceCapabilities],
) -> str:
    """Render an autopsy report. ``correlations[i]`` is the enrichment for
    ``report.clusters[i]`` (or None when the cluster had no id / wasn't enriched)."""
    cards = []
    failed = 0
    all_services: set[str] = set()
    for cluster, corr in zip(report.clusters, correlations):
        errors = corr.merged_errors if corr else []
        findings = corr.findings if corr else []
        services = corr.merged_services if corr else {}
        all_services.update(services)
        window = corr.window if corr else _fallback_window()
        has_errors = bool(errors)
        case_mod, _, _ = _status_class(cluster.status, has_errors)
        if case_mod == "failed":
            failed += 1
        cards.append(_card(
            no=f"Cluster {len(cards) + 1:02d}",
            endpoint_verb=cluster.method or "—",
            endpoint_path=cluster.url or "—",
            status_http=f"HTTP {cluster.status}" if cluster.status else "",
            status=cluster.status, has_errors=has_errors,
            meta=f"id {cluster.correlation_id or '—'} · {len(cluster.tests)} tests affected",
            findings=findings, services=services, errors=errors, window=window,
            tests_line="tests: " + ", ".join(t.test or "?" for t in cluster.tests),
            deep_link=_first_deep_link(corr) if corr else None,
        ))
    masthead = _masthead(
        title="Failure report · triage of run failures",
        generated=report.generatedAt or "—",
        window_min=f"{report.sinceMinutes or 15}m",
        vitals=[
            ("clusters", str(len(report.clusters)), True),
            ("failed", str(failed), True),
            ("services", str(len(all_services)), False),
        ],
    )
    body = _sources_strip(sources) + f'<main class="cases">{"".join(cards)}</main>'
    return _page(title="logopsy — failure report", masthead=masthead, body=body)


def _fallback_window() -> TimeWindow:
    return TimeWindow.last(15)
```

**Step 4: Run** `python -m pytest tests/test_render.py -v` → PASS (all). **Step 5: Checkpoint.**

---

### Task 7: CLI side-effect helper `_write_and_open`

**Files:** Modify `src/logopsy/cli.py`; test `tests/test_cli_dashboard.py` (create).

**Step 1: Write the failing test**

```python
# tests/test_cli_dashboard.py
"""Dashboard wiring: file is written, --no-open suppresses the browser launch."""
from __future__ import annotations

from pathlib import Path

import logopsy.cli as cli


def test_write_and_open_writes_file_and_respects_no_open(tmp_path, monkeypatch, capsys):
    opened = []
    monkeypatch.setattr(cli.webbrowser, "open", lambda url: opened.append(url))
    out = tmp_path / "report.html"
    path = cli._write_and_open("<!doctype html><html></html>", out=out, no_open=True)
    assert Path(path).read_text(encoding="utf-8").startswith("<!doctype html>")
    assert opened == []                       # --no-open: never launched
    assert str(out) in capsys.readouterr().out  # path always printed


def test_write_and_open_launches_browser_when_allowed(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(cli.webbrowser, "open", lambda url: opened.append(url))
    out = tmp_path / "r.html"
    cli._write_and_open("<x>", out=out, no_open=False)
    assert len(opened) == 1
```

**Step 2: Run** `python -m pytest tests/test_cli_dashboard.py -v` → FAIL (`_write_and_open` undefined).

**Step 3: Implement** — add imports and helper to `cli.py`:

```python
# add to the import block near the top of cli.py:
import tempfile
import webbrowser

# add with the other helpers (after _emit):
def _default_report_path() -> Path:
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    base = Path(tempfile.gettempdir()) / "logopsy"
    base.mkdir(parents=True, exist_ok=True)
    return base / f"report-{ts}.html"


def _write_and_open(html: str, *, out: Path | None, no_open: bool) -> Path:
    """Write the report to ``out`` (or a temp path), print it, open in a browser
    unless suppressed. The single side-effecting sink for every --dashboard path."""
    path = out or _default_report_path()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html, encoding="utf-8")
    typer.echo(f"report written: {path}")
    if not no_open:
        webbrowser.open(path.as_uri())
    return path
```

**Step 4: Run** `python -m pytest tests/test_cli_dashboard.py -v` → PASS.

**Step 5: Checkpoint.**

---

### Task 8: Wire `--dashboard` / `--no-open` / `--out` into `trace` and `tx`

**Files:** Modify `src/logopsy/cli.py`; test `tests/test_cli_dashboard.py`.

**Step 1: Write the failing test**

```python
from typer.testing import CliRunner

from logopsy.cli import app

runner = CliRunner()


def test_trace_dashboard_writes_html(tmp_path, monkeypatch):
    # Force the CLI's registry to the fake one so no real Datadog call happens.
    from tests.conftest import FakeLogSource
    from logopsy.models import LogLevel, LogRecord
    from logopsy.sources.base import SourceRegistry

    rec = LogRecord(service="svc", level=LogLevel.ERROR,
                    message="x-ibm-client-id=[] boom", trace_id="TR1")
    reg = SourceRegistry(); reg.register(FakeLogSource([rec]))
    monkeypatch.setattr("logopsy.cli._registry", lambda: reg)
    monkeypatch.setattr("logopsy.cli.webbrowser.open", lambda url: None)

    out = tmp_path / "t.html"
    res = runner.invoke(app, ["trace", "TR1", "--dashboard", "--no-open", "--out", str(out)])
    assert res.exit_code == 0, res.output
    body = out.read_text(encoding="utf-8")
    assert body.startswith("<!doctype html>") and "IBM API Gateway creds missing" in body
```

**Step 2: Run** `python -m pytest tests/test_cli_dashboard.py -k trace_dashboard -v` → FAIL (unknown `--dashboard`).

**Step 3: Implement** — add three options to `trace` and `tx`, render when `--dashboard`. Replace the body of `trace` (mirror for `tx`):

```python
@app.command()
def trace(
    trace_id: str = typer.Argument(...),
    minutes: int = typer.Option(15, "--minutes", "-m"),
    at: datetime = typer.Option(None, "--at"),
    json_out: bool = typer.Option(False, "--json"),
    dashboard: bool = typer.Option(False, "--dashboard", help="Render an HTML report and open it."),
    no_open: bool = typer.Option(False, "--no-open", help="Write the report but do not open a browser."),
    out: Path = typer.Option(None, "--out", help="Report path (default: temp dir)."),
) -> None:
    """Correlate a trace id across all configured sources."""
    reg = _registry()
    result = asyncio.run(service.correlate_id(reg, trace_id=trace_id, minutes=minutes, at=at))
    if dashboard:
        from logopsy import render
        html = render.render_correlation(result, sources=service.list_sources(reg))
        _write_and_open(html, out=out, no_open=no_open)
        return
    _emit_correlation(result, json_out)
```

Apply the identical change to `tx` (swap `trace_id=` for `tx_id=` and the docstring). Import `render` lazily inside the branch (keeps CLI start-up cheap).

**Step 4: Run** `python -m pytest tests/test_cli_dashboard.py -v` → PASS. Add an equivalent `tx --dashboard` test mirroring the trace one (tx_id on the record + `["tx", "TX1", ...]`).

**Step 5: Checkpoint.**

---

### Task 9: Wire `autopsy --dashboard` and fix the output-mode bug (cli.py:131)

**Files:** Modify `src/logopsy/cli.py`; test `tests/test_cli_dashboard.py`.

**Background:** `autopsy` currently always `json.dumps(result)` regardless of `--json` (the bug). Make it three modes: **text** (default), **`--json`**, **`--dashboard`**. The dashboard path loads the report and correlates each cluster itself (keeping rich `CorrelationResult`s), since `autopsy_summary` returns a lossy dict.

**Step 1: Write the failing test**

```python
def test_autopsy_default_is_text_not_json(tmp_path, monkeypatch):
    # Point autopsy at a report with no configured sources; assert text, not raw JSON.
    import logopsy.cli as cli
    from logopsy.models import AutopsyReport, AutopsyCluster

    report = AutopsyReport(generatedAt="2026-06-30T16:04:11Z", clusterCount=1,
                           clusters=[AutopsyCluster(method="POST", url="/x", status=500, txId="TXA")])
    monkeypatch.setattr("logopsy.cli.find_autopsy_dir", lambda: tmp_path)
    monkeypatch.setattr("logopsy.autopsy.load_report", lambda d: report)
    from logopsy.sources.base import SourceRegistry
    monkeypatch.setattr("logopsy.cli._registry", lambda: SourceRegistry())

    res = runner.invoke(app, ["autopsy"])
    assert res.exit_code == 0, res.output
    assert not res.output.lstrip().startswith("{")     # bug fixed: not raw JSON by default
    assert "/x" in res.output


def test_autopsy_dashboard_writes_html(tmp_path, monkeypatch):
    import logopsy.cli as cli
    from logopsy.models import AutopsyReport, AutopsyCluster

    report = AutopsyReport(generatedAt="2026-06-30T16:04:11Z", clusterCount=1,
                           clusters=[AutopsyCluster(method="POST", url="/orders/submit", status=500, txId="TXA")])
    monkeypatch.setattr("logopsy.cli.find_autopsy_dir", lambda: tmp_path)
    monkeypatch.setattr("logopsy.autopsy.load_report", lambda d: report)
    from logopsy.sources.base import SourceRegistry
    monkeypatch.setattr("logopsy.cli._registry", lambda: SourceRegistry())
    monkeypatch.setattr("logopsy.cli.webbrowser.open", lambda url: None)

    out = tmp_path / "a.html"
    res = runner.invoke(app, ["autopsy", "--dashboard", "--no-open", "--out", str(out)])
    assert res.exit_code == 0, res.output
    body = out.read_text(encoding="utf-8")
    assert body.startswith("<!doctype html>") and "/orders/submit" in body
```

**Step 2: Run** `python -m pytest tests/test_cli_dashboard.py -k autopsy -v` → FAIL (default still JSON; `--dashboard` unknown).

**Step 3: Implement** — rewrite the tail of `autopsy` and add a text printer. Add the same three options (`dashboard`, `no_open`, `out`). Replace from the `try/except` onward:

```python
    # (inside autopsy, options now include dashboard/no_open/out)
    reg = _registry()
    if dashboard:
        from logopsy import autopsy as autopsy_reader
        from logopsy import render
        try:
            report = autopsy_reader.load_report(autopsy_dir)
        except AutopsyArtifactsMissing as e:
            typer.secho(str(e), fg="red")
            raise typer.Exit(2)
        correlations = []
        for cluster in report.clusters:
            if cluster.correlation_id:
                correlations.append(asyncio.run(service.correlate_id(
                    reg,
                    tx_id=cluster.tx_id,
                    trace_id=None if cluster.tx_id else cluster.trace_id,
                    minutes=minutes,
                )))
            else:
                correlations.append(None)
        html = render.render_autopsy(report, correlations, sources=service.list_sources(reg))
        _write_and_open(html, out=out, no_open=no_open)
        return

    try:
        result = asyncio.run(
            service.autopsy_summary(reg, autopsy_dir=autopsy_dir, enrich=enrich, minutes=minutes)
        )
    except AutopsyArtifactsMissing as e:
        typer.secho(str(e), fg="red")
        raise typer.Exit(2)
    if json_out:
        typer.echo(json.dumps(result, indent=2, default=str))
        return
    _print_autopsy(result)
```

Add `json_out` + the new options to the `autopsy` signature (it currently has no `--json` wired to behavior):

```python
    json_out: bool = typer.Option(False, "--json"),
    dashboard: bool = typer.Option(False, "--dashboard", help="Render an HTML report and open it."),
    no_open: bool = typer.Option(False, "--no-open"),
    out: Path = typer.Option(None, "--out"),
```

Add the text printer with the other pretty-printers:

```python
def _print_autopsy(summary: dict) -> None:
    typer.echo(f"autopsy · generated {summary.get('generatedAt')} · clusters {summary.get('clusterCount')}")
    for c in summary.get("clusters", []):
        typer.echo(f"  {c.get('endpoint')}  [{c.get('status')}]  tests={c.get('tests_affected')}")
        for f in c.get("findings", []) or []:
            typer.echo(f"    • {f}")
```

**Step 4: Run** `python -m pytest tests/test_cli_dashboard.py -v` → PASS. Then full suite: `python -m pytest -v` → all green (confirm no existing test regressed).

**Step 5: Checkpoint.**

---

### Task 10: Smoke-test the real HTML in a browser + update README

**Files:** Modify `README.md`.

**Step 1:** Generate a real report against the fake-data path and eyeball it. From a Python REPL or a scratch script (do NOT add to the repo):

```python
# scratch only
import asyncio, webbrowser
from logopsy import render
from logopsy.models import *
# build a CorrelationResult by hand or via correlate() over a FakeLogSource,
# then: open(p, "w", encoding="utf-8").write(render.render_correlation(r, sources=caps))
```

Confirm: dark default loads, the `light` toggle button flips the palette, beats show tooltips on hover, `<details>` raw evidence expands, deep-link button is present. (Reference the locked look in `docs/plans/dashboard-mock.html`.)

**Step 2:** Add a `--dashboard` blurb to `README.md` under usage — the three commands that support it, `--no-open` for CI, and `--out PATH`. Keep it to ~5 lines, matching the README's existing voice.

**Step 3: Run** the full suite one last time: `python -m pytest -v` → all green.

**Step 4: Final checkpoint.** Feature complete.

---

## Done criteria

- `trace`, `tx`, `autopsy` accept `--dashboard`, `--no-open`, `--out`.
- `render.py` is pure (no imports of `webbrowser`/`tempfile`; no I/O); `service.py` and `mcp_server.py` unchanged.
- `autopsy` default output is text (bug fixed), `--json` emits JSON, `--dashboard` emits HTML.
- Reports are standalone dark-default HTML, zero external requests, open in a browser, and match the locked mock.
- `python -m pytest -v` fully green.
