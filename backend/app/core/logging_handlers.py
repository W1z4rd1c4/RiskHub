from __future__ import annotations

import copy
import json
import logging
import logging.handlers
import os
import queue
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from io import TextIOWrapper
from pathlib import Path
from types import ModuleType
from typing import IO, Any, Literal

import structlog

_fcntl: ModuleType | None
try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    _fcntl = None

ROTATION_CONFIG_FILENAME = ".log_rotation_config.json"
DEFAULT_LOG_QUEUE_MAXSIZE = 10_000
DEFAULT_ROTATION_CONFIG_CHECK_INTERVAL_SECONDS = 1.0
_module_logger = logging.getLogger(__name__)


def is_audit_log_record(record: Any) -> bool:
    """Return True if a LogRecord represents an audit/SIEM event that must never be dropped."""
    if not isinstance(record, logging.LogRecord):
        return False
    if record.name == "audit" or record.name.startswith("audit."):
        return True
    if getattr(record, "feature", None) == "audit":
        return True
    msg = getattr(record, "msg", None)
    return isinstance(msg, dict) and msg.get("feature") == "audit"


class PrivateRequestFilter(logging.Filter):
    """Do not persist OAuth parameters or OAuthLib request representations."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name == "oauthlib" or record.name.startswith("oauthlib."):
            record.msg = "OAuth protocol diagnostic"
            record.args = ()
            record.exc_info = None
            record.exc_text = None
        if record.name == "uvicorn.access" and isinstance(record.args, tuple) and len(record.args) == 5:
            remote, method, uri, version, status = record.args
            if isinstance(uri, str) and uri.startswith(("/api/oauth/", "/mcp")):
                record.args = (remote, method, uri.partition("?")[0], version, status)
        return True


class AuditFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return record.name == "audit" or record.name.startswith("audit.")


class NonAuditFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return record.name != "audit" and not record.name.startswith("audit.")


def publish_log_rotation_config(
    *,
    log_directory: Path,
    app_rotation_size_mb: int,
    app_retention_count: int,
    audit_rotation_size_mb: int,
    audit_retention_count: int,
) -> Path:
    """Atomically publish shared log rotation settings so sibling workers reload without restart."""
    log_directory.mkdir(parents=True, exist_ok=True)
    target_path = log_directory / ROTATION_CONFIG_FILENAME
    payload = {
        "version": 1,
        "epoch_ns": time.time_ns(),
        "app_rotation_size_mb": int(app_rotation_size_mb),
        "app_retention_count": int(app_retention_count),
        "audit_rotation_size_mb": int(audit_rotation_size_mb),
        "audit_retention_count": int(audit_retention_count),
    }
    encoded = json.dumps(payload, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        dir=log_directory,
        prefix=f"{ROTATION_CONFIG_FILENAME}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target_path)
    except BaseException:
        with suppress(OSError):
            tmp_path.unlink()
        raise
    return target_path


def _parse_positive_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= 1 else None


def stat_log_rotation_config(path: Path | None) -> tuple[int, int, int, int] | None:
    if path is None:
        return None
    try:
        st = os.stat(path)
        return (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def read_published_log_rotation_config(log_directory: Path) -> dict[str, int] | None:
    """Read and validate published shared log rotation settings from disk, if present."""
    target_path = log_directory / ROTATION_CONFIG_FILENAME
    try:
        raw = target_path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    app_size_mb = _parse_positive_int(data.get("app_rotation_size_mb"))
    app_count = _parse_positive_int(data.get("app_retention_count"))
    audit_size_mb = _parse_positive_int(data.get("audit_rotation_size_mb"))
    audit_count = _parse_positive_int(data.get("audit_retention_count"))
    if app_size_mb is None or app_count is None or audit_size_mb is None or audit_count is None:
        return None
    return {
        "app_rotation_size_mb": app_size_mb,
        "app_retention_count": app_count,
        "audit_rotation_size_mb": audit_size_mb,
        "audit_retention_count": audit_count,
    }


class LockedRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """Multi-process-safe RotatingFileHandler guarded by flock, inode checks, and shared rotation config sync."""

    def __init__(
        self,
        filename: str | os.PathLike[str],
        mode: str = "a",
        maxBytes: int = 0,
        backupCount: int = 0,
        encoding: str | None = None,
        delay: bool = False,
        errors: str | None = None,
        *,
        config_section: Literal["app", "audit"] | None = None,
        rotation_config_path: str | os.PathLike[str] | None = None,
        config_check_interval_seconds: float = DEFAULT_ROTATION_CONFIG_CHECK_INTERVAL_SECONDS,
        on_config_synced: Callable[[dict[str, int], tuple[int, int, int, int]], None] | None = None,
    ) -> None:
        self._dev_ino: tuple[int, int] | None = None
        self._stream_pid: int | None = None
        self._lock_file: IO[str] | None = None
        self._lock_pid: int | None = None
        self._emit_error_count = 0
        base_path = Path(os.path.abspath(os.fspath(filename)))
        self._lock_path = base_path.with_name(f".{base_path.name}.lock")
        self._config_section = config_section
        self._config_check_interval_seconds = max(0.0, config_check_interval_seconds)
        self._on_config_synced = on_config_synced
        self._rotation_config_path: Path | None = (
            Path(os.path.abspath(os.fspath(rotation_config_path)))
            if rotation_config_path is not None
            else (base_path.with_name(ROTATION_CONFIG_FILENAME) if config_section is not None else None)
        )
        self._rotation_config_sig: tuple[int, int, int, int] | None = self._stat_rotation_config()
        self._last_config_check_at: float = time.monotonic()
        super().__init__(
            filename,
            mode=mode,
            maxBytes=maxBytes,
            backupCount=backupCount,
            encoding=encoding,
            delay=delay,
            errors=errors,
        )

    def _stat_rotation_config(self) -> tuple[int, int, int, int] | None:
        return stat_log_rotation_config(self._rotation_config_path)

    def _sync_rotation_config_if_changed(self) -> None:
        if self._config_section is None or self._rotation_config_path is None:
            return
        if self._config_check_interval_seconds > 0.0:
            now = time.monotonic()
            if now - self._last_config_check_at < self._config_check_interval_seconds:
                return
            self._last_config_check_at = now
        sig = self._stat_rotation_config()
        if sig is None or sig == self._rotation_config_sig:
            return
        try:
            raw = self._rotation_config_path.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, ValueError, TypeError):
            return
        if not isinstance(data, dict):
            return
        size_mb = _parse_positive_int(data.get(f"{self._config_section}_rotation_size_mb"))
        retention_count = _parse_positive_int(data.get(f"{self._config_section}_retention_count"))
        if size_mb is None or retention_count is None:
            return
        self.maxBytes = size_mb * 1024 * 1024
        self.backupCount = retention_count
        self._rotation_config_sig = sig
        if self._on_config_synced is not None:
            synced_values: dict[str, int] = {
                f"{self._config_section}_rotation_size_mb": size_mb,
                f"{self._config_section}_retention_count": retention_count,
            }
            other_section = "audit" if self._config_section == "app" else "app"
            other_size_mb = _parse_positive_int(data.get(f"{other_section}_rotation_size_mb"))
            other_count = _parse_positive_int(data.get(f"{other_section}_retention_count"))
            if other_size_mb is not None and other_count is not None:
                synced_values[f"{other_section}_rotation_size_mb"] = other_size_mb
                synced_values[f"{other_section}_retention_count"] = other_count
            with suppress(Exception):
                self._on_config_synced(synced_values, sig)

    def _open(self) -> TextIOWrapper:
        stream = super()._open()
        self._stream_pid = os.getpid()
        try:
            st = os.fstat(stream.fileno())
            self._dev_ino = (st.st_dev, st.st_ino)
        except OSError:
            self._dev_ino = None
        return stream

    def reopen_after_fork(self, *, reopen: bool = False) -> None:
        """Reset inherited handler locks and file streams cleanly in a forked child process."""
        self.createLock()
        if self.stream is not None:
            with suppress(OSError, RuntimeError, ValueError):
                self.stream.close()
            self.stream = None
        self._dev_ino = None
        self._stream_pid = None
        if self._lock_file is not None:
            with suppress(OSError, RuntimeError, ValueError):
                self._lock_file.close()
            self._lock_file = None
        self._lock_pid = None
        if reopen and not self.delay:
            self.stream = self._open()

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
        pid = os.getpid()
        if self.stream is None:
            self.stream = self._open()
            return
        if self._stream_pid != pid:
            with suppress(OSError, RuntimeError, ValueError):
                self.stream.close()
            self.stream = None
            self._dev_ino = None
            self._stream_pid = None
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
            self._stream_pid = None
            self.stream = self._open()

    def emit(self, record: logging.LogRecord) -> None:
        lock_file: IO[str] | None = None
        locked = False
        try:
            lock_file = self._ensure_lock_file()
            if lock_file is not None and _fcntl is not None:
                _fcntl.flock(lock_file.fileno(), _fcntl.LOCK_EX)
                locked = True
            self._sync_rotation_config_if_changed()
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

    def handleError(self, record: logging.LogRecord) -> None:
        self._emit_error_count += 1
        super().handleError(record)

    def close(self) -> None:
        self.acquire()
        try:
            super().close()
            self._dev_ino = None
            self._stream_pid = None
            if self._lock_file is not None:
                with suppress(OSError):
                    self._lock_file.close()
                self._lock_file = None
            self._lock_pid = None
        finally:
            self.release()


def _is_audit_handler(handler: logging.Handler) -> bool:
    if isinstance(handler, LockedRotatingFileHandler) and handler._config_section == "audit":
        return True
    return any(isinstance(f, AuditFilter) for f in getattr(handler, "filters", ()))


def _is_console_stream_handler(handler: logging.Handler) -> bool:
    return isinstance(handler, logging.StreamHandler) and not isinstance(handler, logging.FileHandler)


def _acquire_handler_lock(lock: Any, timeout: float) -> bool:
    if timeout <= 0.0:
        return bool(lock.acquire(blocking=False))
    return bool(lock.acquire(timeout=timeout))


def _invoke_handler_record(handler: logging.Handler, record: logging.LogRecord) -> bool:
    before_errors = getattr(handler, "_emit_error_count", 0)
    try:
        if "handle" in handler.__dict__ or type(handler).handle is not logging.Handler.handle:
            handler.handle(record)
        else:
            handler.emit(record)
    except Exception:
        return False
    return getattr(handler, "_emit_error_count", 0) == before_errors


def _emit_to_handler_bounded(
    handler: logging.Handler,
    record: logging.LogRecord,
    *,
    lock_timeout: float,
) -> bool:
    lock = getattr(handler, "lock", None)
    if lock is not None:
        if not _acquire_handler_lock(lock, lock_timeout):
            return False
        try:
            return _invoke_handler_record(handler, record)
        finally:
            lock.release()
    return _invoke_handler_record(handler, record)


class _FlushBarrier:
    __slots__ = ("event",)

    def __init__(self) -> None:
        self.event = threading.Event()


class FlushableQueueListener(logging.handlers.QueueListener):
    """Background QueueListener with deterministic flush barriers and safe shutdown."""

    def __init__(
        self,
        log_queue: queue.Queue[Any],
        *handlers: logging.Handler,
        respect_handler_level: bool = False,
        sentinel_timeout: float = 2.0,
        stop_timeout: float = 5.0,
    ) -> None:
        super().__init__(log_queue, *handlers, respect_handler_level=respect_handler_level)
        self._typed_queue: queue.Queue[Any] = log_queue
        self._sentinel_timeout = sentinel_timeout
        self._stop_timeout = stop_timeout
        self.evicted_audit_records = 0
        self.evicted_non_audit_records = 0
        self.drained_audit_records = 0
        self.requeued_audit_records = 0
        self._last_drain_remaining_audit_records = 0
        self._shutdown_requested = False
        self._sentinel_enqueued = False

    @property
    def is_alive(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def handle(self, record: Any) -> None:
        if isinstance(record, _FlushBarrier):
            for handler in self.handlers:
                with suppress(OSError):
                    handler.flush()
            record.event.set()
            return
        super().handle(record)

    def _emit_sync_during_shutdown(self, item: Any, *, lock_timeout: float = 0.25) -> bool:
        """Synchronously emit an item during shutdown, returning True iff every matching audit target emitted."""
        if isinstance(item, _FlushBarrier):
            for handler in self.handlers:
                lock = getattr(handler, "lock", None)
                if lock is not None:
                    if not _acquire_handler_lock(lock, lock_timeout):
                        continue
                    try:
                        with suppress(OSError):
                            handler.flush()
                    finally:
                        lock.release()
                else:
                    with suppress(OSError):
                        handler.flush()
            item.event.set()
            return True

        if "handle" in self.__dict__ or type(self).handle is not FlushableQueueListener.handle:
            try:
                self.handle(item)
            except Exception:
                return False
            return True

        record = self.prepare(item)
        matched_audit = 0
        emitted_audit = 0
        matched_non_console = 0
        emitted_non_console = 0
        matched_any = 0
        emitted_any = 0

        for handler in self.handlers:
            if self.respect_handler_level and record.levelno < handler.level:
                continue
            if not handler.filter(record):
                continue
            matched_any += 1
            is_audit = _is_audit_handler(handler)
            is_console = _is_console_stream_handler(handler)
            if is_audit:
                matched_audit += 1
            if not is_console:
                matched_non_console += 1

            per_handler_timeout = min(lock_timeout, 0.05) if is_console else lock_timeout
            if _emit_to_handler_bounded(handler, record, lock_timeout=per_handler_timeout):
                emitted_any += 1
                if is_audit:
                    emitted_audit += 1
                if not is_console:
                    emitted_non_console += 1

        if matched_audit > 0:
            return emitted_audit == matched_audit
        if matched_non_console > 0:
            return emitted_non_console == matched_non_console
        return matched_any > 0 and emitted_any == matched_any

    def _requeue_audit_record_safely(self, record: Any) -> bool:
        """Re-queue an undelivered audit record, evicting a non-audit item if a concurrent producer filled the queue."""
        try:
            self._typed_queue.put_nowait(record)
            return True
        except queue.Full:
            pass
        try:
            self._typed_queue.put(record, timeout=min(self._sentinel_timeout, 0.1))
            return True
        except queue.Full:
            pass
        sentinel = getattr(self, "_sentinel", None)
        stashed: list[Any] = []
        evicted_space = False
        max_scan = max(self._typed_queue.maxsize, 1)
        for _ in range(max_scan):
            try:
                existing = self._typed_queue.get_nowait()
            except queue.Empty:
                evicted_space = True
                break
            if not evicted_space and existing is not sentinel and not is_audit_log_record(existing):
                if isinstance(existing, _FlushBarrier):
                    self._emit_sync_during_shutdown(existing, lock_timeout=0.0)
                else:
                    self.evicted_non_audit_records += 1
                evicted_space = True
                break
            stashed.append(existing)
        for stashed_item in stashed:
            with suppress(queue.Full):
                self._typed_queue.put_nowait(stashed_item)
        if evicted_space:
            try:
                self._typed_queue.put_nowait(record)
                return True
            except queue.Full:
                pass
        try:
            self._typed_queue.put(record, timeout=self._sentinel_timeout)
            return True
        except queue.Full:
            return False

    def enqueue_sentinel(self) -> None:
        self._shutdown_requested = True
        sentinel = getattr(self, "_sentinel", None)
        try:
            self._typed_queue.put(sentinel, timeout=self._sentinel_timeout)
            self._sentinel_enqueued = True
            return
        except queue.Full:
            pass

        # Queue is full under stall/backpressure:
        # 1) Prioritize evicting non-audit records first.
        # 2) Only synchronously emit audit records if audit records alone fill the queue.
        # 3) NEVER discard an audit record whose _emit_sync_during_shutdown returned False.
        entries: list[tuple[bool, Any]] = []
        max_drain = max(self._typed_queue.maxsize, 1) + 4
        for _ in range(max_drain):
            try:
                item = self._typed_queue.get_nowait()
            except queue.Empty:
                break
            if item is sentinel:
                continue
            if isinstance(item, _FlushBarrier):
                self._emit_sync_during_shutdown(item)
                continue
            entries.append((is_audit_log_record(item), item))

        maxsize = self._typed_queue.maxsize
        target_kept = max(maxsize - 1, 0) if maxsize > 0 else len(entries)
        excess = max(0, len(entries) - target_kept)

        kept_after_non_audit: list[tuple[bool, Any]] = []
        for is_audit, item in entries:
            if not is_audit and excess > 0:
                self.evicted_non_audit_records += 1
                excess -= 1
                continue
            kept_after_non_audit.append((is_audit, item))

        final_requeue: list[Any] = []
        audit_emit_failed = False
        for is_audit, item in kept_after_non_audit:
            if is_audit and excess > 0:
                timeout = 0.0 if audit_emit_failed else 0.25
                if self._emit_sync_during_shutdown(item, lock_timeout=timeout):
                    self.evicted_audit_records += 1
                    excess -= 1
                    continue
                audit_emit_failed = True
            final_requeue.append(item)

        for item in final_requeue:
            if is_audit_log_record(item):
                self._requeue_audit_record_safely(item)
            else:
                try:
                    self._typed_queue.put_nowait(item)
                except queue.Full:
                    self.evicted_non_audit_records += 1

        try:
            self._typed_queue.put(sentinel, timeout=self._sentinel_timeout)
            self._sentinel_enqueued = True
        except queue.Full:
            self._sentinel_enqueued = False

    def drain_queued_audit_records(self) -> int:
        """Synchronously emit any audit records remaining in the queue if shutdown join times out.

        Any undelivered audit records are preserved back into the queue ahead of
        the shutdown sentinel so the still-alive listener thread drains them once
        unblocked.
        """
        drained = 0
        undelivered_audit: list[Any] = []
        sentinel = getattr(self, "_sentinel", None)
        requeue_sentinel = self._shutdown_requested and not self._sentinel_enqueued
        audit_emit_failed = False

        while True:
            try:
                item = self._typed_queue.get_nowait()
            except queue.Empty:
                break
            if item is sentinel:
                requeue_sentinel = True
                continue
            if isinstance(item, _FlushBarrier):
                self._emit_sync_during_shutdown(item)
                continue
            if is_audit_log_record(item):
                timeout = 0.0 if audit_emit_failed else 0.25
                if self._emit_sync_during_shutdown(item, lock_timeout=timeout):
                    drained += 1
                    self.drained_audit_records += 1
                else:
                    audit_emit_failed = True
                    undelivered_audit.append(item)

        remaining = 0
        for pending in undelivered_audit:
            if self._requeue_audit_record_safely(pending):
                remaining += 1
            elif self._emit_sync_during_shutdown(pending, lock_timeout=0.25):
                drained += 1
                self.drained_audit_records += 1
        self.requeued_audit_records += remaining
        self._last_drain_remaining_audit_records = remaining

        if requeue_sentinel:
            try:
                self._typed_queue.put_nowait(sentinel)
                self._sentinel_enqueued = True
            except queue.Full:
                self._sentinel_enqueued = False
        return drained

    def flush(self, timeout: float = 5.0) -> bool:
        thread = self._thread
        if thread is None or not thread.is_alive():
            return True
        barrier = _FlushBarrier()
        try:
            self._typed_queue.put(barrier, timeout=timeout)
        except queue.Full:
            return False
        return barrier.event.wait(timeout=timeout)

    def stop_and_wait(self, timeout: float | None = None) -> bool:
        """Stop the listener thread and return True iff the thread actually terminated."""
        join_timeout = self._stop_timeout if timeout is None else timeout
        thread = self._thread
        if thread is None:
            return True
        if thread.is_alive():
            self.enqueue_sentinel()
            thread.join(timeout=join_timeout)
        if thread.is_alive():
            drained = self.drain_queued_audit_records()
            remaining = self._last_drain_remaining_audit_records
            if remaining > 0:
                _module_logger.warning(
                    "FlushableQueueListener.stop() timed out after %.2fs while listener thread is still alive; "
                    "drained %d queued audit record(s) synchronously, left %d undelivered audit record(s) queued "
                    "ahead of shutdown sentinel, and skipped closing handlers.",
                    join_timeout,
                    drained,
                    remaining,
                )
            else:
                _module_logger.warning(
                    "FlushableQueueListener.stop() timed out after %.2fs while listener thread is still alive; "
                    "drained %d queued audit record(s) synchronously and skipped closing handlers.",
                    join_timeout,
                    drained,
                )
            return False
        self._thread = None
        return True

    def stop(self) -> None:
        self.stop_and_wait()


class StructlogQueueHandler(logging.handlers.QueueHandler):
    """Non-blocking QueueHandler that preserves structlog dicts and foreign request context."""

    def __init__(
        self,
        log_queue: queue.Queue[Any],
        *,
        context_processor: Callable[[Any, str, structlog.types.EventDict], structlog.types.EventDict] | None = None,
        on_fork_reset: Callable[[], queue.Queue[Any] | tuple[queue.Queue[Any], Sequence[logging.Handler]]]
        | None = None,
        audit_enqueue_timeout: float = 1.0,
        fallback_handlers: Sequence[logging.Handler] = (),
        respect_handler_level: bool = True,
        non_audit_fallback_lock_timeout: float = 0.05,
    ) -> None:
        super().__init__(log_queue)
        self._typed_queue: queue.Queue[Any] = log_queue
        self._context_processor = context_processor
        self._on_fork_reset = on_fork_reset
        self._audit_enqueue_timeout = audit_enqueue_timeout
        self._fallback_handlers: tuple[logging.Handler, ...] = tuple(fallback_handlers)
        self._respect_handler_level = respect_handler_level
        self._non_audit_fallback_lock_timeout = max(0.0, non_audit_fallback_lock_timeout)
        self._pid = os.getpid()
        self.dropped_records = 0
        self.audit_fallback_records = 0

    def prepare(self, record: logging.LogRecord) -> logging.LogRecord:
        cloned = copy.copy(record)
        if not isinstance(cloned.msg, dict) and self._context_processor is not None:
            captured = self._context_processor(None, "", {})
            if captured:
                setattr(cloned, "_riskhub_log_context", captured)
        return cloned

    def _emit_audit_fallback(self, record: logging.LogRecord) -> bool:
        if not self._fallback_handlers:
            return False
        matched_audit = 0
        emitted_audit = 0
        emitted_any = 0

        for handler in self._fallback_handlers:
            if self._respect_handler_level and record.levelno < handler.level:
                continue
            # Evaluate filter BEFORE acquiring any handler lock so stalled non-matching
            # handlers (e.g. app_handler with NonAuditFilter) are never contended on.
            if not handler.filter(record):
                continue
            if _is_audit_handler(handler):
                matched_audit += 1
                before_errors = getattr(handler, "_emit_error_count", 0)
                try:
                    handler.handle(record)
                    if getattr(handler, "_emit_error_count", 0) == before_errors:
                        emitted_audit += 1
                        emitted_any += 1
                except Exception:
                    self.handleError(record)
            else:
                # Non-audit / console fallback handlers use bounded lock acquisition so a
                # stalled stdout pipe or app_handler cannot freeze the calling thread.
                lock = getattr(handler, "lock", None)
                if lock is not None:
                    if not _acquire_handler_lock(lock, self._non_audit_fallback_lock_timeout):
                        continue
                    try:
                        if _invoke_handler_record(handler, record):
                            emitted_any += 1
                    except Exception:
                        self.handleError(record)
                    finally:
                        lock.release()
                else:
                    try:
                        if _invoke_handler_record(handler, record):
                            emitted_any += 1
                    except Exception:
                        self.handleError(record)

        succeeded = (emitted_audit == matched_audit) if matched_audit > 0 else (emitted_any > 0)
        if succeeded:
            self.audit_fallback_records += 1
        return succeeded

    def enqueue(self, record: logging.LogRecord) -> None:
        pid = os.getpid()
        if pid != self._pid and self._on_fork_reset is not None:
            reset_result = self._on_fork_reset()
            if isinstance(reset_result, tuple):
                fresh_queue, fresh_fallback_handlers = reset_result
                self._fallback_handlers = tuple(fresh_fallback_handlers)
            else:
                fresh_queue = reset_result
            self.queue = fresh_queue
            self._typed_queue = fresh_queue
            self._pid = pid
        try:
            self._typed_queue.put_nowait(record)
        except queue.Full:
            if is_audit_log_record(record):
                if self._emit_audit_fallback(record):
                    return
                try:
                    self._typed_queue.put(record, timeout=self._audit_enqueue_timeout)
                    return
                except queue.Full:
                    pass
            self.dropped_records += 1


def _restore_captured_log_context(
    _logger: Any,
    _method_name: str,
    event_dict: structlog.types.EventDict,
) -> structlog.types.EventDict:
    record = event_dict.get("_record")
    captured = getattr(record, "_riskhub_log_context", None)
    if isinstance(captured, dict):
        for key, value in captured.items():
            event_dict.setdefault(key, value)
    return event_dict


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
        _restore_captured_log_context,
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
    config_check_interval_seconds: float = DEFAULT_ROTATION_CONFIG_CHECK_INTERVAL_SECONDS,
    on_config_synced: Callable[[dict[str, int], tuple[int, int, int, int]], None] | None = None,
) -> logging.handlers.RotatingFileHandler:
    handler = LockedRotatingFileHandler(
        log_file,
        maxBytes=size_bytes,
        backupCount=backup_count,
        encoding="utf-8",
        config_section="audit" if audit else "app",
        config_check_interval_seconds=config_check_interval_seconds,
        on_config_synced=on_config_synced,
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
