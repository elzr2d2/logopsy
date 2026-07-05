"""The generic LogSource adapter contract + a process-wide registry.

This is the seam that lets logopsy "integrate flawlessly with other log
services". Add a backend by subclassing ``LogSource`` and implementing two
methods; everything above (correlation, CLI, MCP) works unchanged.

    class LokiLogSource(LogSource):
        name = "loki"
        def capabilities(self) -> SourceCapabilities: ...
        async def search(self, query: LogQuery) -> LogSearchResult: ...

    registry.register(LokiLogSource())
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from logopsy.models import (
    LogQuery,
    LogSearchResult,
    SourceCapabilities,
    TimeWindow,
)


class LogSource(ABC):
    """Adapter to one observability backend.

    Contract:
      * ``search`` MUST NOT raise for backend/auth/timeout problems — it returns a
        ``LogSearchResult`` with ``.error`` set. A failing source must never hang
        or crash a correlation across the others. (Programmer errors may raise.)
      * ``search`` MUST stamp ``source=self.name`` on every emitted record.
    """

    #: Unique adapter id, e.g. "datadog". Override in the subclass.
    name: str = "abstract"

    @abstractmethod
    def capabilities(self) -> SourceCapabilities:
        """Declare what this adapter supports and whether it is configured."""

    @abstractmethod
    async def search(self, query: LogQuery) -> LogSearchResult:
        """Run a normalized query and return normalized, summarized results."""

    # ── Convenience helpers built on search() — adapters rarely override these ──

    async def by_trace(self, trace_id: str, window: TimeWindow) -> LogSearchResult:
        return await self.search(LogQuery(trace_id=trace_id, window=window))

    async def by_tx(self, tx_id: str, window: TimeWindow) -> LogSearchResult:
        return await self.search(LogQuery(tx_id=tx_id, window=window))

    def deep_link(self, query: LogQuery) -> str | None:  # noqa: ARG002
        """Optional UI deep link for manual lookup. Default: none."""
        return None


class SourceRegistry:
    """Holds the active set of adapters. The CLI/MCP build one of these at startup."""

    def __init__(self) -> None:
        self._sources: dict[str, LogSource] = {}

    def register(self, source: LogSource, *, replace: bool = True) -> None:
        if source.name in self._sources and not replace:
            raise ValueError(f"source '{source.name}' already registered")
        self._sources[source.name] = source

    def get(self, name: str) -> LogSource:
        if name not in self._sources:
            raise KeyError(f"no log source registered as '{name}'")
        return self._sources[name]

    def all(self) -> list[LogSource]:
        return list(self._sources.values())

    def configured(self) -> list[LogSource]:
        """Only sources whose credentials are present and usable."""
        return [s for s in self._sources.values() if s.capabilities().configured]

    def names(self) -> list[str]:
        return list(self._sources)

    def clear(self) -> None:
        self._sources.clear()


#: Default process-wide registry. Tests build their own to stay isolated.
registry = SourceRegistry()
