# core/logging_config.py

from __future__ import annotations

import contextlib
import logging
import logging.handlers
import os
import queue
from pathlib import Path

import discord

LOG_FORMAT = "[{asctime}] [{levelname:<8}] {name}:{funcName}:{lineno} - {message}"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


class PerModuleFileHandler(logging.Handler):
    """Route each log record to `logs/<module>/<module>.log` with rotation."""

    def __init__(
        self,
        base_dir: Path,
        max_bytes: int = 10 * 1024 * 1024,  # 10 MiB per file
        backup_count: int = 5,
    ) -> None:
        super().__init__(level=logging.DEBUG)
        self.base_dir = base_dir
        self.max_bytes = max_bytes
        self.backup_count = backup_count
        self._handlers: dict[str, logging.handlers.RotatingFileHandler] = {}

    def _resolve_module_name(self, logger_name: str) -> str:
        if not logger_name or logger_name == "root":
            return "root"
        top_level = logger_name.split(".", 1)[0].strip()
        # Sanitize directory and file names.
        safe = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in top_level)
        return safe or "root"

    def _get_handler(self, module_name: str) -> logging.handlers.RotatingFileHandler:
        handler = self._handlers.get(module_name)
        if handler is None:
            module_dir = self.base_dir / module_name
            module_dir.mkdir(parents=True, exist_ok=True)
            log_file = module_dir / f"{module_name}.log"

            handler = logging.handlers.RotatingFileHandler(
                filename=log_file,
                maxBytes=self.max_bytes,
                backupCount=self.backup_count,
                encoding="utf-8",
            )
            handler.setLevel(logging.DEBUG)
            if self.formatter is not None:
                handler.setFormatter(self.formatter)
            self._handlers[module_name] = handler
        return handler

    def emit(self, record: logging.LogRecord) -> None:
        try:
            module_name = self._resolve_module_name(record.name)
            handler = self._get_handler(module_name)
            handler.emit(record)
        except Exception:  # noqa: BLE001
            self.handleError(record)

    def close(self) -> None:
        try:
            for handler in self._handlers.values():
                handler.close()
            self._handlers.clear()
        finally:
            super().close()


@contextlib.contextmanager
def setup_logging(
    logs_dir: Path | None = None,
    console_level: int = logging.INFO,
    file_level: int = logging.INFO,
):
    """Configure non-blocking console and per-module DEBUG file logging."""
    if logs_dir is None:
        logs_dir = Path(os.getenv("LOGS_DIR", "logs"))
    logs_dir.mkdir(parents=True, exist_ok=True)

    file_formatter = logging.Formatter(
        fmt=LOG_FORMAT,
        datefmt=DATE_FORMAT,
        style="{",
    )

    per_module_handler = PerModuleFileHandler(base_dir=logs_dir)
    per_module_handler.setLevel(file_level)
    per_module_handler.setFormatter(file_formatter)

    console_handler = logging.StreamHandler()
    console_handler.setLevel(console_level)
    if discord.utils.stream_supports_colour(console_handler.stream):
        console_formatter: logging.Formatter = discord.utils._ColourFormatter()  # noqa: SLF001
    else:
        console_formatter = file_formatter
    console_handler.setFormatter(console_formatter)

    # Keep disk and stream I/O off the asyncio event loop.
    log_queue: queue.SimpleQueue[logging.LogRecord] = queue.SimpleQueue()
    queue_handler = logging.handlers.QueueHandler(log_queue)
    listener = logging.handlers.QueueListener(
        log_queue,
        console_handler,
        per_module_handler,
        respect_handler_level=True,
    )

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.DEBUG)
    root_logger.handlers.clear()
    root_logger.addHandler(queue_handler)

    # Let key libraries emit DEBUG records and propagate them to the root queue handler.
    for logger_name in (
        "core",
        "server",
        "uvicorn",
        "uvicorn.error",
        "uvicorn.access",
        "aiohttp",
    ):
        mod_logger = logging.getLogger(logger_name)
        mod_logger.setLevel(logging.DEBUG)
        mod_logger.handlers.clear()
        mod_logger.propagate = True

    mod_logger = logging.getLogger("discord")
    mod_logger.setLevel(logging.INFO)
    mod_logger.handlers.clear()
    mod_logger.propagate = True

    logging.captureWarnings(capture=True)
    listener.start()
    try:
        yield
    finally:
        listener.stop()
        per_module_handler.close()


logger = logging.getLogger("main")
