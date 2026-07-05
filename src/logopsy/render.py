"""Render correlation / autopsy results as a self-contained HTML report.

Pure functions only — no I/O, no correlation, no browser. ``cli.py`` owns those
side effects. Output is a complete standalone document (dark "morgue" palette by
default) safe to write to a file and open in a browser. Zero external requests.
"""
from __future__ import annotations

from html import escape as _html_escape

from logopsy.models import (
    AutopsyReport,
    CorrelationResult,
    LogLevel,
    LogRecord,
    SourceCapabilities,
    TimeWindow,
)

# Contents of the <style>...</style> block from docs/plans/dashboard-mock.html,
# verbatim (CSS only — not the <style> tags). It already defaults to the dark
# palette (:root = dark, body.light = light override).
_CSS = """
  :root{
    --slab:#14181C; --bone:#1B2025; --panel2:#10151A; --ink:#D7DDE2; --muted:#828B93;
    --rule:#2C333A; --blood:#D9655F; --clinical:#56AEAE; --amber:#D29B52;
    --grid:rgba(255,255,255,.035); --codebg:rgba(255,255,255,.07);
    --mono:ui-monospace,"Cascadia Code","SF Mono",Menlo,Consolas,monospace;
    --sans:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
  }
  body.light{
    --slab:#E4E7EA; --bone:#F5F6F7; --panel2:#fbfcfc; --ink:#15181C; --muted:#6B7178;
    --rule:#C2C7CC; --blood:#9E2B25; --clinical:#2C7A7B; --amber:#B0772A;
    --grid:rgba(21,24,28,.03); --codebg:rgba(21,24,28,.06);
  }
  *{box-sizing:border-box}
  html{-webkit-text-size-adjust:100%}
  body{
    margin:0; background:var(--slab); color:var(--ink); font-family:var(--sans);
    font-size:15px; line-height:1.55; transition:background .2s,color .2s;
    background-image:
      linear-gradient(var(--slab),var(--slab)),
      repeating-linear-gradient(0deg,transparent 0 38px,var(--grid) 38px 39px);
  }
  .wrap{max-width:920px; margin:0 auto; padding:32px 24px 96px}

  /* label / report voice */
  .lab{font-family:var(--mono); text-transform:uppercase; letter-spacing:.16em; font-size:11px; color:var(--muted)}
  .mono{font-family:var(--mono)}

  /* masthead */
  .masthead{border:1.5px solid var(--ink); background:var(--bone); padding:20px 22px}
  .masthead-top{display:flex; justify-content:space-between; align-items:baseline; gap:16px; flex-wrap:wrap}
  .mark{font-family:var(--mono); font-weight:700; text-transform:uppercase; letter-spacing:.22em; font-size:18px}
  .mark span{color:var(--blood)}
  .top-right{display:flex; align-items:center; gap:16px}
  .examined{font-family:var(--mono); font-size:12px; color:var(--muted)}
  .examined b{color:var(--ink); font-weight:600}
  .theme-btn{font-family:var(--mono); text-transform:uppercase; letter-spacing:.1em; font-size:10.5px;
    color:var(--muted); background:transparent; border:1px solid var(--rule); padding:5px 9px; cursor:pointer;
    transition:color .12s,border-color .12s}
  .theme-btn:hover,.theme-btn:focus-visible{color:var(--ink); border-color:var(--ink); outline:none}
  .masthead h1{font-family:var(--mono); font-weight:700; text-transform:uppercase; letter-spacing:.1em;
    font-size:13px; margin:0; color:var(--muted)}
  .vitals{display:flex; gap:28px; margin-top:16px; padding-top:14px; border-top:1px solid var(--rule); flex-wrap:wrap}
  .vital .lab{display:block; margin-bottom:2px}
  .vital .num{font-family:var(--mono); font-size:22px; font-weight:700; line-height:1}
  .vital .num.bad{color:var(--blood)}

  /* sources strip */
  .sources{display:flex; gap:18px; align-items:center; padding:10px 22px; margin-top:-1.5px;
    border:1.5px solid var(--ink); border-top:none; background:var(--bone); flex-wrap:wrap}
  .sources .lab{margin-right:4px}
  .src{font-family:var(--mono); font-size:12px; display:inline-flex; align-items:center; gap:6px}
  .src::before{content:""; width:8px; height:8px; border-radius:50%}
  .src.on::before{background:var(--clinical)}
  .src.off::before{background:var(--rule); box-shadow:inset 0 0 0 1.5px var(--muted)}
  .src.off{color:var(--muted)}

  /* cluster cards */
  .cases{margin-top:30px; display:flex; flex-direction:column; gap:22px}
  .case{background:var(--bone); border:1px solid var(--rule); border-left:4px solid var(--clinical)}
  .case.failed{border-left-color:var(--blood)}
  .case.warn{border-left-color:var(--amber)}
  .case-hd{display:flex; justify-content:space-between; align-items:flex-start; gap:16px;
    padding:16px 20px 14px; border-bottom:1px dashed var(--rule)}
  .case-no{font-family:var(--mono); text-transform:uppercase; letter-spacing:.18em; font-size:11px; color:var(--muted)}
  .endpoint{font-family:var(--mono); font-size:17px; font-weight:600; margin:3px 0 0; word-break:break-all}
  .endpoint .verb{color:var(--clinical)}
  .case.failed .endpoint .verb{color:var(--blood)}
  .meta{font-family:var(--mono); font-size:12px; color:var(--muted); margin-top:7px}
  .meta b{color:var(--ink); font-weight:600}

  .status{font-family:var(--mono); text-transform:uppercase; letter-spacing:.12em; font-size:11px; font-weight:700;
    white-space:nowrap; padding:6px 10px; border:1.5px solid; display:inline-flex; gap:8px; align-items:center}
  .status .http{opacity:.7; font-weight:600}
  .status.s-failed{color:var(--blood); border-color:var(--blood); background:rgba(158,43,37,.06)}
  .status.s-critical{color:var(--amber); border-color:var(--amber); background:rgba(176,119,42,.07)}

  .body{padding:18px 20px 20px}

  /* root cause — the hero block */
  .cause{border:1px solid var(--rule); border-left:none; background:var(--slab); padding:0}
  .cause .lab{display:block; padding:9px 14px; background:var(--ink); color:var(--bone); letter-spacing:.2em}
  .cause.failed .lab{background:var(--blood); color:#fff}
  .finding{display:flex; gap:11px; padding:13px 14px; border-top:1px solid var(--rule); font-size:14.5px}
  .finding:first-of-type{border-top:none}
  .finding::before{content:"\\25B8"; color:var(--blood); font-family:var(--mono); flex:0 0 auto; line-height:1.5}
  .finding.none{color:var(--muted); font-style:italic}
  .finding.none::before{color:var(--rule)}
  .finding code{font-family:var(--mono); font-size:13px; background:var(--codebg); padding:1px 5px; border-radius:2px}

  /* services rollup — inline text, no charts */
  .roll{font-family:var(--mono); font-size:12.5px; color:var(--muted); margin:16px 0 6px}
  .roll b{color:var(--ink)}
  .roll .sep{color:var(--rule); margin:0 7px}

  /* error timeline — the signature, beats on a flat baseline (real events only) */
  .flat-wrap{margin-top:6px; border:1px solid var(--rule); background:var(--panel2); padding:10px 12px 8px}
  .flat-hd{display:flex; justify-content:space-between; font-family:var(--mono); font-size:10.5px;
    letter-spacing:.12em; text-transform:uppercase; color:var(--muted); margin-bottom:2px}
  svg.flat{display:block; width:100%; height:54px}
  .flat .base{fill:none; stroke:var(--clinical); stroke-width:1.5}
  .flat .grid{stroke:var(--rule); stroke-width:1; stroke-dasharray:2 4}
  .flat .stem{stroke:var(--rule); stroke-width:1}
  .beat{cursor:default}
  .beat circle{stroke:var(--panel2); stroke-width:1.5}
  .beat .info{fill:var(--muted)}
  .beat .warn{fill:var(--amber)}
  .beat .error{fill:var(--blood)}
  .flat-ax{display:flex; justify-content:space-between; font-family:var(--mono); font-size:10.5px; color:var(--muted); margin-top:1px}
  .chain{font-family:var(--mono); font-size:11px; color:var(--muted)}
  .chain b{color:var(--ink)}

  /* footer: tests + deep link */
  .ev{margin-top:18px; display:flex; justify-content:space-between; align-items:center; gap:12px; flex-wrap:wrap}
  .tests{font-family:var(--mono); font-size:11.5px; color:var(--muted)}
  a.dd{font-family:var(--mono); text-transform:uppercase; letter-spacing:.1em; font-size:12px; font-weight:700;
    color:var(--clinical); text-decoration:none; border:1.5px solid var(--clinical); padding:9px 14px;
    display:inline-flex; gap:8px; align-items:center; transition:background .12s,color .12s}
  a.dd:hover,a.dd:focus-visible{background:var(--clinical); color:var(--bone); outline:none}
  a.dd:focus-visible{box-shadow:0 0 0 3px rgba(44,122,123,.35)}

  /* raw evidence — collapsible */
  details.raw{margin-top:14px; border:1px solid var(--rule); background:var(--panel2)}
  details.raw>summary{font-family:var(--mono); text-transform:uppercase; letter-spacing:.12em; font-size:10.5px;
    color:var(--muted); padding:9px 14px; cursor:pointer; list-style:none; display:flex; align-items:center; gap:8px}
  details.raw>summary::-webkit-details-marker{display:none}
  details.raw>summary::before{content:"\\25B8"; transition:transform .12s; font-size:9px}
  details.raw[open]>summary::before{transform:rotate(90deg)}
  details.raw>summary:hover,details.raw>summary:focus-visible{color:var(--ink); outline:none}
  details.raw>summary .ct{margin-left:auto; color:var(--rule)}
  .log{border-top:1px solid var(--rule); font-family:var(--mono); font-size:11.5px; line-height:1.5;
    padding:10px 14px; overflow-x:auto; white-space:pre; color:var(--muted)}
  .log .ln{display:block; white-space:pre}
  .log .t{color:var(--muted)}
  .log .s{color:var(--ink)}
  .log .lv-error{color:var(--blood)} .log .lv-warn{color:var(--amber)} .log .lv-info{color:var(--clinical)}

  /* tooltip */
  #tip{position:fixed; z-index:9; pointer-events:none; opacity:0; transform:translateY(2px);
    background:var(--ink); color:var(--bone); font-family:var(--mono); font-size:11px; line-height:1.4;
    padding:7px 9px; max-width:280px; transition:opacity .1s}
  #tip b{color:var(--bone)} #tip .lv{text-transform:uppercase; letter-spacing:.1em}
  #tip .lv.error{color:var(--blood)} #tip .lv.warn{color:var(--amber)} #tip .lv.info{color:var(--clinical)}

  footer{margin-top:34px; font-family:var(--mono); font-size:11px; color:var(--muted); text-align:center; letter-spacing:.08em}

  /* draw-on-load: baseline draws, beats fade in (no synthetic waveform) */
  .base{stroke-dasharray:var(--len); stroke-dashoffset:var(--len); animation:trace 1.1s ease-out forwards}
  .beat{opacity:0; animation:fadebeat .3s ease-out forwards}
  @keyframes trace{to{stroke-dashoffset:0}}
  @keyframes fadebeat{to{opacity:1}}
  @media (prefers-reduced-motion:reduce){
    .base,.beat{animation:none; stroke-dashoffset:0; opacity:1}
  }
  @media (max-width:560px){
    .case-hd{flex-direction:column} .vital .num{font-size:19px}
  }
"""

# Contents of the <script>...</script> block from the mock, verbatim (JS only).
# It wires beat tooltips and the light/dark toggle button. Defined before
# ``_page`` so the page builder can interpolate it.
_JS = """
  var tip=document.getElementById('tip');
  document.querySelectorAll('.beat').forEach(function(b){
    b.addEventListener('mouseenter',function(){
      var lv=b.dataset.lv;
      tip.innerHTML='<span class="lv '+lv+'">'+lv+'</span> · '+b.dataset.ts+'<br><b>'+b.dataset.svc+'</b><br>'+b.dataset.msg;
      tip.style.opacity='1';
    });
    b.addEventListener('mousemove',function(e){
      tip.style.left=Math.min(e.clientX+14,window.innerWidth-300)+'px';
      tip.style.top=(e.clientY+16)+'px';
    });
    b.addEventListener('mouseleave',function(){tip.style.opacity='0';});
  });
  var btn=document.getElementById('themeBtn');
  btn.addEventListener('click',function(){
    var light=document.body.classList.toggle('light');
    btn.textContent=light?'dark':'light';
    btn.setAttribute('aria-pressed',light?'true':'false');
  });
"""


def _esc(s: object) -> str:
    """HTML-escape any value (None -> empty)."""
    return _html_escape(str(s), quote=True) if s is not None else ""


def _page(*, title: str, masthead: str, body: str, extra_css: str = "") -> str:
    """Wrap rendered fragments in a complete standalone HTML document."""
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{_esc(title)}</title>\n<style>{_CSS}{extra_css}</style></head>\n"
        f'<body>\n<div class="wrap">\n{masthead}\n{body}\n</div>\n'
        '<div id="tip"></div>\n'
        f"<script>{_JS}</script>\n</body></html>\n"
    )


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


def _findings_html(findings: list[str]) -> str:
    if not findings:
        return (
            '<div class="finding none"><div>no findings derived — '
            "open the evidence link below to investigate manually</div></div>"
        )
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


def _autopsy_cards(
    report: AutopsyReport,
    correlations: list[CorrelationResult | None],
) -> tuple[list[str], int, set[str]]:
    """Per-cluster triage cards. Returns (cards, failed_count, all_services)."""
    cards: list[str] = []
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
            meta=(
                f"id {cluster.correlation_id or '—'} · {len(cluster.tests)} "
                f"test{'' if len(cluster.tests) == 1 else 's'} affected"
            ),
            findings=findings, services=services, errors=errors, window=window,
            tests_line="tests: " + ", ".join(t.test or "?" for t in cluster.tests),
            deep_link=_first_deep_link(corr) if corr else None,
        ))
    return cards, failed, all_services


def render_autopsy(
    report: AutopsyReport,
    correlations: list[CorrelationResult | None],
    *,
    sources: list[SourceCapabilities],
) -> str:
    """Render an autopsy report. ``correlations[i]`` is the enrichment for
    ``report.clusters[i]`` (or None when the cluster had no id / wasn't enriched)."""
    cards, failed, all_services = _autopsy_cards(report, correlations)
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
