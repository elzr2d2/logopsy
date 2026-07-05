---
name: add-log-source
description: Use when adding a new observability backend adapter to logopsy (Loki, ELK, CloudWatch, ...), wiring a LogSource subclass, or when a new adapter breaks multi-source correlation.
---

# Add a Log Source Adapter

## Overview

Everything above `sources/base.py` is backend-agnostic. Adding a backend touches
exactly two places: a new adapter file and one registry line. If you edit
anything else, you are doing it wrong.

## Contract (both rules are load-bearing)

1. `search()` **never raises** for backend/auth/timeout errors. Catch them and
   return `LogSearchResult(source=self.name, query=..., window=query.window,
   error="<why>")`. One dead source must not break correlation across others.
2. Every emitted `LogRecord` is stamped `source=self.name`.
   `LogSearchResult.from_records()` does not do this for you.

## Steps

1. Create `src/logopsy/sources/<backend>.py`, subclass `LogSource`:
   - set `name = "<backend>"`
   - `capabilities()` → `SourceCapabilities` with honest flags;
     `configured` = credentials present, `detail` = why not when absent
   - `search(query: LogQuery)` → translate structured fields (`trace_id`,
     `tx_id`, `service`, `level`, `text`) into backend syntax; pass
     `query.raw` through **verbatim** when set; map rows to `LogRecord`
     (use `LogLevel.coerce` for levels); build the result with
     `LogSearchResult.from_records(...)` and set `deep_link` if the backend
     has a UI.
2. Register in `config.build_registry()` — one line.
3. Test with a fake, no real backend: copy the shape of
   `tests/conftest.py::FakeLogSource`. Required cases:
   - not-configured returns `.error`, does not raise
   - backend 500/timeout returns `.error`, does not raise
   - records are stamped with the adapter's `name`
   - `raw` query passed through verbatim

## Verify

```bash
pytest -q                      # whole suite still green
logopsy sources                # new backend listed with configured-state
```

Then have the `adapter-reviewer` agent check the contract rules.

## Common mistakes

| Mistake | Fix |
|---|---|
| Raising on HTTP error | Return `LogSearchResult` with `.error` set |
| Forgetting `source=` stamp on records | Set it in the row-mapping loop |
| Translating `raw` queries | `raw` is verbatim pass-through, always |
| Registering conditionally | Always register; `configured` flag handles absence |
