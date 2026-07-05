"""logopsy — log autopsy across any observability backend.

Lift the Datadog-specific autopsy query logic out of the Node `autopsy-run.js`
spine and put it behind a generic ``LogSource`` adapter, so the same
correlation core works against Datadog today and Loki / ELK / CloudWatch
tomorrow. Exposed as both a CLI (``logopsy``) and an MCP server
(``logopsy-mcp``) over one shared service layer.
"""

from logopsy.models import (
    AutopsyCluster,
    CorrelationResult,
    LogQuery,
    LogRecord,
    SourceCapabilities,
    TimeWindow,
)
from logopsy.sources.base import LogSource, registry

__all__ = [
    "AutopsyCluster",
    "CorrelationResult",
    "LogQuery",
    "LogRecord",
    "LogSource",
    "SourceCapabilities",
    "TimeWindow",
    "registry",
]

__version__ = "0.1.0"
