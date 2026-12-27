# Repository Guidelines

## Project Structure & Module Organization

`src/logopsy/` contains the installable Python package. Keep CLI behavior in
`cli.py`, MCP transport in `mcp_server.py`, business logic in `service.py`,
correlation heuristics in `correlate.py`, shared Pydantic models in `models.py`,
HTML report generation in `render.py`, the command-center page in
`command_center.py`, run-history persistence in `history.py`, live service status in
`awareness.py`, and MCP server discovery in `mcp_discovery.py`. Log backends live under
`src/logopsy/sources/`; `base.py` defines the adapter contract and
`datadog.py` is the current concrete implementation. Tests live in `tests/`, with
fixtures in `tests/conftest.py`. Planning and dashboard reference artifacts are in
`docs/plans/`. `gsd-loop/` is a separate automation helper, not part of the
logopsy package.

## Build, Test, and Development Commands

Install locally with all development and MCP dependencies:

```bash
pip install -e '.[mcp,dev]'
```

Run the full test suite:

```bash
pytest -q
```

Run one file or one test:

```bash
pytest tests/test_core.py -q
pytest tests/test_core.py::test_correlate_over_fake_source -q
```

Useful local entry points after installation:

```bash
logopsy sources
logopsy search -s datadog --raw "service:foo" -m 30
logopsy-mcp
```

## Coding Style & Naming Conventions

Target Python 3.10+. Use 4-space indentation, type hints, and small functions
that preserve the existing dependency direction: CLI/MCP shells call
`service.py`, which calls correlation and source adapters. Prefer explicit
Pydantic models over unstructured dictionaries at module boundaries. Test names
use `test_*` and should describe behavior, for example
`test_datadog_not_configured_returns_error_not_raise`.

## Testing Guidelines

The suite uses `pytest`, `pytest-asyncio`, and `respx`; async tests work without
extra decorators because `asyncio_mode = "auto"` is configured in
`pyproject.toml`. Add focused tests for adapter behavior, service behavior, and
render output when changing those areas. Backend failures should be tested as
returned `LogSearchResult.error` values, not raised exceptions.

## Commit & Pull Request Guidelines

This checkout does not include Git history, so use standard concise, imperative
commit subjects such as `Add Loki source adapter` or `Fix dashboard render test`.
PRs should summarize the behavior change, list test commands run, mention any
configuration changes, and include screenshots or generated HTML paths for
dashboard UI changes.

## Security & Configuration Tips

Do not commit `.env` or real Datadog credentials. Use `.env.example` as the
template for `DD_API_KEY`, `DD_APP_KEY`, and `DD_SITE`. New source adapters must
keep credentials isolated in configuration and must not let one failing backend
break multi-source correlation.
