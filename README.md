# logopsy

> **Status: frozen (Dec 2026).** Working and tested, not actively developed.
> On 17 recorded code faults from a public dataset, it names the failing service in 10
> (0 before the last change). Slow requests are mostly out of its reach. Untested against
> live Datadog, Grafana and Sentry accounts.

**Log autopsy across any observability backend.** Correlate test-run failures with
backend logs — Datadog today, Loki / ELK / CloudWatch tomorrow — from one shared
core, exposed as both a **CLI** and an **MCP server**.

logopsy lifts the Datadog-specific query logic out of the Node `autopsy-run.js`
spine (in the private test-automation repo) and puts it behind a generic
`LogSource` adapter. The autopsy correlation core stays the same; the backend
becomes a plug-in.

```
                       ┌──────────────┐      ┌──────────────┐
   CLI  (typer) ──┐    │              │      │  Datadog     │
                  ├──▶ │  service.py  │ ──▶  │  Loki        │  (adapters,
   MCP server  ──┘     │  correlate   │      │  ELK …       │   one interface)
                       └──────────────┘      └──────────────┘
                              │
                     reads .claude/autopsy/last-autopsy.json
                     (produced by the Node spine — not re-run here)
```

## Why

The original autopsy is excellent but **Datadog is hardcoded** in
`datadog-query.js`. To "integrate flawlessly with other log services", the only
thing that should change per backend is one adapter. Everything above the
adapter line — clustering correlation, root-cause findings, the CLI, the MCP
tools — is backend-agnostic.

## Install

```bash
pip install -e .            # core + CLI
pip install -e '.[mcp]'     # + MCP server
pip install -e '.[dev]'     # + test deps
```

Copy `.env.example` → `.env` and fill in your Datadog keys (`DD_API_KEY`,
`DD_APP_KEY`, `DD_SITE`). logopsy auto-loads `.env` next to the `.claude/autopsy`
directory, exactly like the Node spine.

## CLI

```bash
logopsy sources                       # which backends are configured
logopsy trace 1234567890123456789     # correlate a trace id across all sources
logopsy tx 0123456789abcdef01234567   # correlate an x-global-transaction-id
logopsy search -s datadog --raw "service:service-orders status:error" -m 30
logopsy autopsy --enrich              # summarize last autopsy run, re-correlated
logopsy dashboard                     # command center: run history + latest triage
```

Add `--json` to any command for machine-readable output (CI, dashboards).

`trace`, `tx`, and `autopsy` also take `--dashboard` — render the correlation as a
self-contained dark-mode HTML report (zero external requests) and open it in your
browser. Use `--no-open` to write the file without launching a browser (CI), and
`--out PATH` to choose where it lands (default: a temp dir).

```bash
logopsy tx 0123456789abcdef01234567 --dashboard
logopsy autopsy --dashboard --no-open --out report.html
```

### Command center

`logopsy dashboard` renders the whole story in one page: a run-history ledger
(one bar per autopsy run — failure clusters spike red, clean runs tick flat),
source health, and the latest run's triage cards. History accumulates
automatically: every time logopsy reads `last-autopsy.json` it snapshots the
run into `.claude/autopsy/history/` (deduped by `generatedAt`, capped at 50) —
the Node spine is never touched.

```bash
logopsy dashboard                     # open in browser
logopsy dashboard --no-open --out cc.html   # CI artifact
```

### System status

`logopsy status` answers "what is broken right now?" across every service it can
find credentials for. No setup command: it looks in the shell environment, then in
the nearest `.env` up to the git root.

| Service | Variables | Reads |
|---|---|---|
| Datadog | `DD_API_KEY` + `DD_APP_KEY` (`DD_SITE`) | monitors in Alert / Warn / No Data |
| Grafana | `GRAFANA_URL` + `GRAFANA_TOKEN` | firing alerts |
| Alertmanager | `ALERTMANAGER_URL` (`ALERTMANAGER_TOKEN`) | firing alerts |
| Sentry | `SENTRY_AUTH_TOKEN` + `SENTRY_ORG` (`SENTRY_URL`) | unresolved issues seen in the window |

```bash
logopsy status --detect       # what was found, and where; no network calls
logopsy status                # verdict + active signals, worst first
logopsy status --check        # CI gate: exit 0 ok, 1 firing, 3 unknown
```

`--detect` also reports MCP servers per service: ones already configured (project,
user or company-managed config of Claude Code, Claude Desktop, Cursor and VS Code),
marked `official` (only the exact setup the vendor documents) or `custom`, and otherwise the command that adds the vendor's
official one. logopsy never launches or contacts them; it prints no args, env or
headers. The verdict uses API credentials only, so a service reachable just through
MCP is listed as not checked.

A service that cannot be reached, or a cut-off list, makes the verdict `unknown` unless
something is already firing; it never reads as `ok`. All
variables of one service must come from the same place, so a `.env` in a cloned
repo cannot redirect a token held in your shell. Everything is read-only.

## MCP server

```bash
logopsy-mcp        # stdio transport
```

Register in Cursor / Claude Desktop (`mcp.json`):

```json
{
  "mcpServers": {
    "logopsy": { "command": "logopsy-mcp" }
  }
}
```

Tools exposed: `logopsy_status`, `logopsy_list_sources`, `logopsy_search_logs`,
`logopsy_correlate`, `logopsy_autopsy`.

## Adding a log source

Subclass `LogSource`, implement `capabilities()` + `search()`, register it in
`config.build_registry()`:

```python
from logopsy.sources.base import LogSource
from logopsy.models import LogSearchResult, SourceCapabilities

class LokiLogSource(LogSource):
    name = "loki"

    def capabilities(self) -> SourceCapabilities:
        return SourceCapabilities(name=self.name, configured=bool(self.url))

    async def search(self, query) -> LogSearchResult:
        ...  # translate query -> LogQL, map rows -> LogRecord, return from_records()
```

Contract: `search()` **never raises** for backend/auth/timeout errors — it
returns a `LogSearchResult` with `.error` set, so one failing source never breaks
a correlation across the others.

## Relationship to the Node autopsy spine

| Concern | Owner |
|---|---|
| Run Playwright, walk `test-results/`, cluster HTTP errors | `autopsy-run.js` (unchanged) |
| Query logs, correlate ids, derive findings, expose CLI/MCP | **logopsy** |

logopsy reads the spine's `last-autopsy.json`; it does not re-run tests.

## Tests

```bash
pytest -q
```

`tests/conftest.py` ships a `FakeLogSource` — the core is tested with zero real
backends, proving the adapter seam.
