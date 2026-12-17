from __future__ import annotations

import logging
import logging.handlers
import os
import sys
from collections.abc import Callable
from contextlib import suppress
from io import TextIOWrapper
from pathlib import Path
from types import ModuleType
from typing import IO, Any

import structlog

_fcntl: ModuleType | None
try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    _fcntl = None


class AuditFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return record.name == "audit" or record.name.startswith("audit.")


class NonAuditFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return record.name != "audit" and not record.name.startswith("audit.")


class LockedRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """Multi-process-safe RotatingFileHandler guarded by flock and inode checks."""

    def __init__(
        self,
        filename: str | os.PathLike[str],
        mode: str = "a",
        maxBytes: int = 0,
        backupCount: int = 0,
        encoding: str | None = None,
        delay: bool = False,
        errors: str | None = None,
    ) -> None:
        self._dev_ino: tuple[int, int] | None = None
        self._lock_file: IO[str] | None = None
        self._lock_pid: int | None = None
        base_path = Path(os.path.abspath(os.fspath(filename)))
        self._lock_path = base_path.with_name(f".{base_path.name}.lock")
        super().__init__(
            filename,
            mode=mode,
            maxBytes=maxBytes,
            backupCount=backupCount,
            encoding=encoding,
            delay=delay,
            errors=errors,
        )

    def _open(self) -> TextIOWrapper:
        stream = super()._open()
        try:
            st = os.fstat(stream.fileno())
            self._dev_ino = (st.st_dev, st.st_ino)
        except OSError:
            self._dev_ino = None
        return stream

    def _ensure_lock_file(self) -> IO[str] | None:
        if _fcntl is None:
            return None
        pid = os.getpid()
        if self._lock_file is not None and self._lock_pid != pid:
            with suppress(OSError):
                self._lock_file.close()
            self._lock_file = None
            self._lock_pid = None
        if self._lock_file is None or self._lock_file.closed:
            self._lock_path.parent.mkdir(parents=True, exist_ok=True)
            self._lock_file = open(self._lock_path, "a+", encoding="utf-8")
            self._lock_pid = pid
        return self._lock_file

    def _reopen_if_rotated(self) -> None:
        if self.stream is None:
            self.stream = self._open()
            return
        try:
            st = os.stat(self.baseFilename)
            current_dev_ino: tuple[int, int] | None = (st.st_dev, st.st_ino)
        except FileNotFoundError:
            current_dev_ino = None
        if current_dev_ino != self._dev_ino:
            with suppress(OSError):
                self.stream.flush()
            with suppress(OSError):
                self.stream.close()
            self.stream = None
            self._dev_ino = None
            self.stream = self._open()

    def emit(self, record: logging.LogRecord) -> None:
        lock_file: IO[str] | None = None
        locked = False
        try:
            lock_file = self._ensure_lock_file()
            if lock_file is not None and _fcntl is not None:
                _fcntl.flock(lock_file.fileno(), _fcntl.LOCK_EX)
                locked = True
            self._reopen_if_rotated()
            if self.stream is not None:
                self.stream.seek(0, os.SEEK_END)
            if self.shouldRollover(record):
                self.doRollover()
            logging.FileHandler.emit(self, record)
        except Exception:
            self.handleError(record)
        finally:
            if locked and lock_file is not None and _fcntl is not None:
                with suppress(OSError):
                    _fcntl.flock(lock_file.fileno(), _fcntl.LOCK_UN)

    def close(self) -> None:
        self.acquire()
        try:
            super().close()
            self._dev_ino = None
            if self._lock_file is not None:
                with suppress(OSError):
                    self._lock_file.close()
                self._lock_file = None
            self._lock_pid = None
        finally:
            self.release()


def resolve_numeric_log_level(log_level: str | int) -> int:
    if isinstance(log_level, int):
        return log_level
    value = getattr(logging, log_level.upper(), None)
    return value if isinstance(value, int) else logging.INFO


def shared_processors(
    context_processor: Callable[[Any, str, structlog.types.EventDict], structlog.types.EventDict],
) -> list[structlog.types.Processor]:
    return [
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso"),
        context_processor,
        structlog.processors.StackInfoRenderer(),
        structlog.processors.UnicodeDecoder(),
    ]


def build_json_formatter(
    processors: list[structlog.types.Processor],
) -> structlog.stdlib.ProcessorFormatter:
    return structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=processors,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.JSONRenderer(),
        ],
    )


def build_console_formatter(
    *,
    processors: list[structlog.types.Processor],
    json_console: bool,
) -> structlog.stdlib.ProcessorFormatter:
    return structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=processors,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.dev.ConsoleRenderer() if not json_console else structlog.processors.JSONRenderer(),
        ],
    )


def build_file_handler(
    *,
    log_file: str,
    size_bytes: int,
    backup_count: int,
    formatter: logging.Formatter,
    audit: bool,
    log_level: str | int = logging.INFO,
) -> logging.handlers.RotatingFileHandler:
    handler = LockedRotatingFileHandler(
        log_file,
        maxBytes=size_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    handler.setFormatter(formatter)
    numeric_level = resolve_numeric_log_level(log_level)
    handler.setLevel(min(numeric_level, logging.INFO) if audit else numeric_level)
    handler.addFilter(AuditFilter() if audit else NonAuditFilter())
    return handler


def build_console_handler(
    *,
    formatter: logging.Formatter,
    log_level: str,
) -> logging.StreamHandler:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)
    handler.setLevel(resolve_numeric_log_level(log_level))
    return handler
