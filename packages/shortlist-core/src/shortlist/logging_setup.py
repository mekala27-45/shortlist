"""structlog configuration.

Console rendering locally, JSON in production. Every log line an adapter emits
carries the adapter name, so a failing source is greppable out of a cron run's
output without knowing anything else about the run.
"""

from __future__ import annotations

import logging
import sys
from typing import Any

import structlog

_CONFIGURED = False


def configure_logging(*, level: str = "INFO", json_output: bool = False) -> None:
    """Install the processor chain. Idempotent."""
    global _CONFIGURED  # noqa: PLW0603
    if _CONFIGURED:
        return

    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=getattr(logging, level.upper(), logging.INFO),
    )
    # These two are chatty at INFO and say nothing a run needs.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    shared: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.UnicodeDecoder(),
    ]
    renderer: Any = (
        structlog.processors.JSONRenderer()
        if json_output
        else structlog.dev.ConsoleRenderer(colors=sys.stdout.isatty())
    )
    if json_output:
        shared.append(structlog.processors.format_exc_info)
    else:
        shared.append(structlog.processors.ExceptionPrettyPrinter())

    structlog.configure(
        processors=[*shared, renderer],
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )
    _CONFIGURED = True


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    """A bound logger. Prefer one per module, named for the module."""
    logger: structlog.stdlib.BoundLogger = structlog.get_logger(name)
    return logger


def reset_logging_for_tests() -> None:
    global _CONFIGURED  # noqa: PLW0603
    _CONFIGURED = False
