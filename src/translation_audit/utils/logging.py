"""Logging configuration with context-friendly formatting."""

from __future__ import annotations

import logging
import sys


def configure_logging(verbose: bool = False) -> None:
    """Configure one stderr handler for the CLI."""

    level = logging.DEBUG if verbose else logging.INFO
    root = logging.getLogger()
    root.setLevel(level)
    for handler in list(root.handlers):
        root.removeHandler(handler)
    handler = logging.StreamHandler(sys.stderr)
    handler.setLevel(level)
    handler.setFormatter(
        logging.Formatter(
            fmt="%(asctime)s %(levelname)s %(name)s %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S",
        )
    )
    root.addHandler(handler)


def task_logger(task_id: str | None = None, chapter_id: str | None = None) -> logging.LoggerAdapter:
    """Return a logger adapter carrying task/chapter context in every line."""

    context = []
    if task_id:
        context.append(f"task={task_id}")
    if chapter_id:
        context.append(f"chapter={chapter_id}")
    prefix = " ".join(context)
    base = logging.getLogger("translation_audit")
    return logging.LoggerAdapter(base, {"context": prefix})


class ContextFormatter(logging.Formatter):
    """Compatibility formatter for adapters used programmatically."""

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        context = getattr(record, "context", "")
        return f"{text} {context}".rstrip()
