# logopsy `--dashboard` — design

Date: 2026-06-30
Status: approved (council-reviewed)

## Purpose

Visual triage report for a failed test run. Today logopsy emits only terminal text
and raw JSON. `--dashboard` renders a self-contained HTML report you open in a
browser to read root-cause findings, error timelines, and Datadog deep-links per
failed cluster — the autopsy story, made scannable.

## Scope

`--dashboard` flag on the three **correlation** commands:

- `autopsy --dashboard`  → renders an `AutopsyReport` (clusters)
- `trace <id> --dashboard` → renders a `CorrelationResult`
- `tx <id> --dashboard`    → renders a `CorrelationResult`

`search` excluded from v1 (flat single-source result, lowest value).

## Delivery

- Render HTML string → write to temp file → `webbrowser.open()`.
- `--no-open` suppresses the browser launch (CI / headless).
- Always print the written path.

## Artifact

- Default: `%TEMP%/logopsy/report-<timestamp>.html`.
- `--out PATH` overrides for sharing / CI artifact archiving.

## Hero view — per-cluster triage cards

One card per failed cluster (autopsy) or one correlation card (trace/tx).

Card contents, in priority order:

1. **Header** — `METHOD /url` + HTTP status badge; service rollup as inline text
   (`service-orders (38) · api-gateway (4)`). No pie/donut charts.
2. **Affected tests** — count + list (autopsy clusters carry `tests[]`).
3. **Findings** — the root-cause heuristics from `correlate.derive_findings`.
   Most prominent block on the card — this is the answer the user came for.
4. **Error timeline strip** — horizontal micro-strip: dots across the time window,
   colored by log level (gray=info, yellow=warn, red=error/critical), service on
   hover. Backed by `merged_errors` sorted by time.
5. **Footer** — one-click **Datadog deep-link** (`deep_link`). #1 time-saver.

Run-level header above the cards: generatedAt, time window, sources
queried/configured, cluster count. Source-health strip showing which adapters
were configured vs errored (`per_source[].error`).

## Architecture

- New module `src/logopsy/render.py`, **stdlib only** (f-strings / `string.Template`).
  No Jinja, no Plotly, no chart lib. Self-contained HTML: inline CSS + minimal
  inline JS (only for hover tooltips). Zero external requests.
- Pure functions: `render_autopsy(report) -> str`, `render_correlation(result) -> str`.
  No I/O inside render.
- `cli.py` owns the side effects: call render → write temp/`--out` → `webbrowser.open`
  unless `--no-open`. Mirrors existing `_print_search` / `_emit_correlation` pattern.
- `service.py` and `mcp_server.py` are **not touched**. HARD rule: no HTML in the
  service layer (keeps it testable + uncoupled from presentation).
- While editing `autopsy` cmd: fix its output-mode handling — currently
  (cli.py:131) it always `json.dumps` regardless of `--json`. Make it
  text (default) / `--json` / `--dashboard`.

## Data already available (no new aggregation)

- `AutopsyReport.clusters[]`: endpoint, status, tx_id/trace_id, tests[].
- `CorrelationResult`: findings, merged_errors (timeline), merged_services
  (rollup), per_source[] (source health + deep_link + error).
- `LogSearchResult`: services{}, levels{}, errors[], deep_link.

## Testing

- Unit-test `render.py` as pure string functions: feed fixture
  `AutopsyReport` / `CorrelationResult`, assert key substrings present
  (status badge, finding text, deep-link href, level classes). No browser, no I/O.
- CLI: assert `--dashboard` writes a file at `--out` and `--no-open` does not open.

## Deferred to v2

- Charts/graphs (error volume over time, service-dependency arrows).
- Cross-run comparison / history diffing (needs run-id + persistence).
- Live-reload / watch mode.
- `search --dashboard`.

## Council provenance

4-member panel (QA end-user, designer, Python maintainer, YAGNI skeptic).
Votes: Hero=cluster cards (unanimous), Artifact=temp+`--out` (unanimous),
Delivery=static HTML auto-open (3-1), Scope=2-2 tie resolved to correlation
commands. Design notes: deep-link is top time-saver; micro-timeline earns its
pixels; kill donut charts; render.py stdlib-only; no HTML in service layer.
