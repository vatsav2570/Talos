"""Rotating-file logging with secret redaction."""

from __future__ import annotations

import logging
import re
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

_secrets: set[str] = set()
_lock = threading.Lock()

_PATTERNS = [
    re.compile(
        r"(?i)(api[-_ ]?key|authorization|bearer|password|passwd|secret|token)(\"?\s*[:=]\s*\"?)([^\s\",;]{6,})"
    ),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"\b[A-Fa-f0-9]{32}\b"),  # Azure OpenAI keys are 32 hex chars
]


def register_secret(value: str | None) -> None:
    """Teach the redactor an exact secret value (e.g. the configured API key)."""
    if value and len(value) >= 6:
        with _lock:
            _secrets.add(value)


def redact(text: object) -> str:
    """Remove registered secrets and secret-looking tokens from ``text``."""
    result = str(text)
    with _lock:
        known = sorted(_secrets, key=len, reverse=True)
    for secret in known:
        result = result.replace(secret, "***REDACTED***")
    result = _PATTERNS[0].sub(lambda m: f"{m.group(1)}{m.group(2)}***REDACTED***", result)
    for pattern in _PATTERNS[1:]:
        result = pattern.sub("***REDACTED***", result)
    return result


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 - never let logging crash the app
            return True
        record.msg = redact(message)
        record.args = ()
        if record.exc_info:
            # Pre-render the traceback so it can be redacted as well.
            formatter = logging.Formatter()
            record.exc_text = redact(formatter.formatException(record.exc_info))
            record.exc_info = None
        return True


def setup_logging(log_dir: Path, level: str = "INFO") -> logging.Logger:
    """Configure the ``desktop_agent`` logger (idempotent)."""
    logger = logging.getLogger("desktop_agent")
    if getattr(logger, "_configured", False):
        logger.setLevel(level.upper())
        return logger
    log_dir.mkdir(parents=True, exist_ok=True)
    logger.setLevel(level.upper())
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(threadName)s %(name)s: %(message)s")
    file_handler = RotatingFileHandler(
        log_dir / "desktop_agent.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8"
    )
    stream_handler = logging.StreamHandler()
    for handler in (file_handler, stream_handler):
        handler.setFormatter(fmt)
        handler.addFilter(RedactingFilter())
        logger.addHandler(handler)
    logger.propagate = False
    logger._configured = True  # type: ignore[attr-defined]
    return logger


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"desktop_agent.{name}")
