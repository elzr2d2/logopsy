# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

logopsy ("log autopsy") correlates test-run failures with backend logs across any
observability platform. Datadog is the only backend wired today; the whole point of
the design is that adding Loki / ELK / CloudWatch is *only* an adapter exercise —
nothing above the adapter line changes.

It does **not** run tests. A separate Node spine (`autopsy-run.js` in the
private test-automation repo) runs Playwright, walks `test-results/`, clusters HTTP
failures, and writes `.claude/autopsy/last-autopsy.json`. logopsy reads that artifact
and re-correlates it through the generic source layer.

## Commands

```bash
pip install -e '.[mcp,dev]'   # everything (core + MCP server + test deps)
pytest -q                      # run the suite
pytest tests/test_core.py -q   # one file
pytest tests/test_core.py::test_name -q   # one test
```

There is no linter/formatter config in the repo. `pytest` is configured in
`pyproject.toml` (`asyncio_mode = "auto"`, so `async def test_*` needs no decorator).

Entry points (from `pyproject.toml [project.scripts]`):
- `logopsy` → `logopsy.cli:app` (Typer CLI)
- `logopsy-mcp` → `logopsy.mcp_server:main` (MCP server over stdio)

## Architecture

The layering is the design. Respect the direction of dependencies:

```
cli.py  ─┐
         ├─▶  service.py  ─▶  correlate.py  ─▶  sources/base.py (LogSource ABC)
mcp_server.py ┘                                        ▲
                                              sources/datadog.py (concrete adapter)
```

- **`models.py`** — all source-agnostic pydantic shapes (`LogQuery`, `LogRecord`,
  `LogSearchResult`, `CorrelationResult`, and the `Autopsy*` artifact mirrors). This
  is the normalized vocabulary; adapters map their backend's native response *onto*
  these so nothing upstream knows which backend produced the data. `LogSearchResult.
  from_records()` is the pure rollup (services/levels/ids/errors) every adapter uses.

- **`sources/base.py`** — the `LogSource` ABC (the seam) and `SourceRegistry`. Two
  contract rules an adapter MUST obey: (1) `search()` **never raises** for
  backend/auth/timeout errors — it returns a `LogSearchResult` with `.error` set, so
  one dead source never breaks correlation across the others; (2) every emitted record
  is stamped `source=self.name`.

- **`correlate.py`** — the backend-agnostic generalization of the Node spine's
  `queryDatadog` + `analyzeCluster`. Fans one id across `registry.configured()`
  concurrently (`asyncio.gather`), de-dupes, merges service rollups, and derives
  root-cause findings. The findings are regex heuristics in `_RULES` /
  `derive_findings` ported from `autopsy-run.js` — edit those to change what counts as
  a "finding".

- **`awareness.py`** — `logopsy status`: auto-detects services from env/.env and
  merges their firing alerts into one verdict. Separate seam from `LogSource`
  (alerts, not logs). Rules: `fetch()` errors become `.error`, and any error,
  cut-off list or no connected service makes the verdict `unknown` (or worse, if
  something is firing), never `ok`. Its models live here, not in `models.py`,
  because only this feature uses them.

- **`mcp_discovery.py`** — finds configured MCP servers per service and knows the
  official ones. Read-only: never launch a configured server, never surface its
  args, env, headers or URL path (secrets).

- **`service.py`** — the only place with business logic. CLI and MCP are thin shells
  over it. Every function takes an explicit `SourceRegistry` (no global state) so it
  is testable with a fake source.

- **`config.py`** — `build_registry()` is where backends get registered (add new
  adapters here). Includes a tiny hand-rolled `.env` loader (no `python-dotenv` dep)
  and `find_autopsy_dir()` which walks up looking for `.claude/autopsy`.

- **`cli.py` / `mcp_server.py`** — thin shells. `cli.py` additionally owns all side
  effects for `--dashboard` (write file, open browser via `_write_and_open`).

- **`render.py`** — pure functions that produce a self-contained dark-mode HTML report
  (zero external requests; CSS is lifted verbatim from `docs/plans/dashboard-mock.html`).
  No I/O, no correlation, no browser — `cli.py` owns those.

- **`command_center.py`** — pure render for `logopsy dashboard`: run-history ledger
  (blood bars = failure clusters, clinical ticks = clean runs), run table, latest-run
  triage cards. Extends `render.py`'s morgue design system; same purity rules.

- **`history.py`** — logopsy-owned run history. `service.load_autopsy()` snapshots
  every report read into `.claude/autopsy/history/<generatedAt>.json` (deduped,
  capped at `HISTORY_CAP=50`) so the command center gets a timeline without any
  Node-spine changes.

- **`autopsy.py`** — reader for the Node spine's `last-autopsy.json`. Raises
  `AutopsyArtifactsMissing` when absent.

## Adding a log source

1. Subclass `LogSource` in `sources/`, set `name`, implement `capabilities()` and
   `search()`. Translate `LogQuery`'s structured fields into the backend's syntax;
   pass `LogQuery.raw` through verbatim when set. Build the result with
   `LogSearchResult.from_records(...)`.
2. Register it in `config.build_registry()`.
3. Nothing else changes. Prove it with a fake, the way `tests/conftest.py`'s
   `FakeLogSource` does — the core is tested with zero real backends, which is the
   assertion that the seam holds.

## Datadog specifics (`sources/datadog.py`)

- Uses Logs Search API v2. "Configured" = both `DD_API_KEY` and `DD_APP_KEY` present.
- `build_query()` mirrors the Node `datadog-query.js`. Note the deliberate quirk:
  trace ids use bare `trace_id:` (a Datadog reserved attribute) — `@dd.trace_id`
  returns 0 results.
- `parse_error_headers()` extracts the `error headers from upstream: { ... }` line
  — the domain root-cause goldmine carrying `x-ibm-client-id` (empty `[]` == config
  gap), `x-global-transaction-id`, etc. This is domain-specific to the upstream
  automation being autopsied.

## Project automation (.claude/)

- Skill `add-log-source` — the adapter recipe with the two contract rules.
- Skill `verify-dashboard` — fixture-render + browser eyeball loop for HTML changes.
- Agent `adapter-reviewer` — reviews `sources/` files against the adapter contract.
- Hook `hooks/pytest-on-edit.py` (PostToolUse) — runs `pytest -q` after any edit
  under `src/logopsy/`; failing output is fed back immediately.

## gsd-loop/

Unrelated to the logopsy package — a bash wrapper that drives a GSD project to
completion across fresh Claude sessions (checkpoint → respawn before context
degrades). See `gsd-loop/README.md`. Key constraint it works around: Stop hooks don't
fire in `claude -p` headless mode, so detection lives in the wrapper, not a hook.
