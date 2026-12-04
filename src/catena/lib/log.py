# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
Rich-backed log output for catena.

The library only emits through loguru; applications (the `catena` CLI,
notebooks, scripts) call `setup()` once to route it through rich.

    CATENA_LOG_LEVEL  minimum level shown on the terminal (default INFO)
    CATENA_LOG_DIR    if set, also write full DEBUG logs there
"""
import os
from pathlib import Path
from typing import Optional

from loguru import logger
from rich.console import Console
from rich.markup import escape

console = Console(stderr=True)

_STYLES = {
    "DEBUG": ("dim", "·"),
    "INFO": ("cyan", "›"),
    "SUCCESS": ("green", "✔"),
    "WARNING": ("yellow", "!"),
    "ERROR": ("bold red", "✖"),
    "CRITICAL": ("bold white on red", "✖"),
}


def _rich_sink(message) -> None:
    record = message.record
    style, icon = _STYLES.get(record["level"].name, ("", "›"))
    console.print(f"[{style}]{icon}[/{style}] {escape(record['message'])}", highlight=False)


def setup(level: Optional[str] = None, log_dir: Optional[str] = None) -> None:
    """Route catena's log output through rich (and optionally to files)."""
    logger.remove()
    logger.add(_rich_sink, level=level or os.environ.get("CATENA_LOG_LEVEL", "INFO"),
               format="{message}")
    log_dir = log_dir or os.environ.get("CATENA_LOG_DIR")
    if log_dir:
        Path(log_dir).mkdir(parents=True, exist_ok=True)
        logger.add(str(Path(log_dir) / "catena_{time:YYYY-MM-DD}.log"), level="DEBUG",
                   format="{time:YYYY-MM-DD HH:mm:ss} {level} {name}: {message}")
