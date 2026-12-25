"""Lightweight rotating file logger for WeChat Group AI.

Writes UTF-8 logs to `<DATA_ROOT>/logs/app.log` (3 MB x 5 backups) for
diagnosing WeChat UIA polling, nickname recognition, image cropping,
stealth window cloaking, backfill, and LLM/Agent execution.
Never logs raw API keys.
"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

_LOGGER: logging.Logger | None = None
_LOG_FILE: Path | None = None


def init_logger(data_root: Path) -> logging.Logger:
    global _LOGGER, _LOG_FILE
    if _LOGGER is not None:
        return _LOGGER

    log_dir = data_root / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    _LOG_FILE = log_dir / "app.log"

    logger = logging.getLogger("WeChatGroupAI")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    if not logger.handlers:
        handler = RotatingFileHandler(
            str(_LOG_FILE),
            maxBytes=3 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        fmt = logging.Formatter(
            "%(asctime)s [%(levelname)s] [%(module)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        handler.setFormatter(fmt)
        logger.addHandler(handler)

    _LOGGER = logger
    return logger


def get_logger() -> logging.Logger:
    if _LOGGER is None:
        return logging.getLogger("WeChatGroupAI")
    return _LOGGER


def get_log_file() -> Path | None:
    return _LOG_FILE


def read_tail_lines(limit: int = 200) -> list[str]:
    if not _LOG_FILE or not _LOG_FILE.exists():
        return []
    try:
        lines = _LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
        return lines[-max(1, min(1000, limit)) :]
    except OSError:
        return []
