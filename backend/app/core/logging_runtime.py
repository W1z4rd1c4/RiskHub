from __future__ import annotations

import atexit
import logging
import os
import queue
import sys
import threading
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path
from typing import IO, Any

import structlog

from app.core import logging_config, logging_handlers

_runtime_lock = threading.RLock()
_active_config_lock = threading.Lock()
_active_queue_listener: logging_handlers.FlushableQueueListener | None = None
_active_listener_handlers: list[logging.Handler] = []
_active_queue_handler: logging_handlers.StructlogQueueHandler | None = None
_at_fork_held_handler_locks: list[Any] = []
_published_rotation_config_sigs: dict[Path, tuple[int, int, int, int] | None] = {}
_redirect_console_to_stderr: bool = False
_module_logger = logging.getLogger(__name__)


def _should_use_async_queue(async_queue: bool | None) -> bool:
    if async_queue is not None:
        return async_queue
    env_override = os.getenv("RISKHUB_ASYNC_LOG_QUEUE", "").strip().lower()
    if env_override in {"1", "true", "yes", "on"}:
        return True
    if env_override in {"0", "false", "no", "off"}:
        return False
    # Keep direct synchronous handlers under pytest so existing handler-inspection
    # and immediate audit-file assertions stay deterministic unless explicitly opted in.
    return "pytest" not in sys.modules


def _select_audit_fallback_handlers(handlers: list[logging.Handler]) -> tuple[logging.Handler, ...]:
    """Return file handlers for audit fallback (audit first), omitting stdout console handlers."""
    audit_handlers: list[logging.Handler] = []
    other_file_handlers: list[logging.Handler] = []
    for handler in handlers:
        if not isinstance(handler, logging.FileHandler):
            continue
        if isinstance(handler, logging_handlers.LockedRotatingFileHandler) and handler._config_section == "audit":
            audit_handlers.append(handler)
        elif any(isinstance(f, logging_handlers.AuditFilter) for f in getattr(handler, "filters", ())):
            audit_handlers.append(handler)
        else:
            other_file_handlers.append(handler)
    return tuple(audit_handlers + other_file_handlers)


def _stop_listener_and_close_handlers(
    listener: logging_handlers.FlushableQueueListener | None,
    handlers: list[logging.Handler],
) -> bool:
    stopped = True
    if listener is not None:
        try:
            stopped = listener.stop_and_wait()
        except Exception:
            stopped = not listener.is_alive
    if stopped:
        for handler in handlers:
            with suppress(Exception):
                handler.close()
    else:
        _module_logger.warning(
            "Previous QueueListener thread remained alive after stop timeout; "
            "skipped closing %d target handler(s) to avoid closing active streams.",
            len(handlers),
        )
    return stopped


def _stop_active_queue_listener_locked() -> bool:
    global _active_queue_listener, _active_listener_handlers, _active_queue_handler
    listener = _active_queue_listener
    handlers = _active_listener_handlers
    _active_queue_listener = None
    _active_listener_handlers = []
    _active_queue_handler = None
    return _stop_listener_and_close_handlers(listener, handlers)


def _discard_inherited_handler_in_child(handler: logging.Handler) -> None:
    if isinstance(handler, logging_handlers.LockedRotatingFileHandler):
        handler.reopen_after_fork(reopen=False)


def _collect_fork_managed_file_handlers() -> list[logging_handlers.LockedRotatingFileHandler]:
    """Return deduplicated LockedRotatingFileHandlers sorted deterministically by id(handler)."""
    by_id: dict[int, logging_handlers.LockedRotatingFileHandler] = {}
    candidates: list[logging.Handler] = list(_active_listener_handlers)
    if _active_queue_handler is not None:
        candidates.extend(_active_queue_handler._fallback_handlers)
    candidates.extend(logging.getLogger().handlers)
    for handler in candidates:
        if isinstance(handler, logging_handlers.LockedRotatingFileHandler):
            by_id[id(handler)] = handler
    return [by_id[handler_id] for handler_id in sorted(by_id)]


def _at_fork_before() -> None:
    global _at_fork_held_handler_locks
    _runtime_lock.acquire()
    held_locks: list[Any] = []
    try:
        for handler in _collect_fork_managed_file_handlers():
            lock = getattr(handler, "lock", None)
            if lock is not None:
                lock.acquire()
                held_locks.append(lock)
        _active_config_lock.acquire()
    except BaseException:
        for lock in reversed(held_locks):
            with suppress(RuntimeError):
                lock.release()
        with suppress(RuntimeError):
            _runtime_lock.release()
        raise
    _at_fork_held_handler_locks = held_locks


def _at_fork_after_in_parent() -> None:
    global _at_fork_held_handler_locks
    held_locks = _at_fork_held_handler_locks
    _at_fork_held_handler_locks = []
    with suppress(RuntimeError):
        _active_config_lock.release()
    for lock in reversed(held_locks):
        with suppress(RuntimeError):
            lock.release()
    with suppress(RuntimeError):
        _runtime_lock.release()


def _at_fork_after_in_child() -> None:
    global _runtime_lock, _active_config_lock, _active_queue_listener
    global _active_listener_handlers, _at_fork_held_handler_locks
    _at_fork_held_handler_locks = []
    _runtime_lock = threading.RLock()
    _active_config_lock = threading.Lock()
    _active_queue_listener = None
    handlers_to_reset = _collect_fork_managed_file_handlers()
    _active_listener_handlers = []
    for handler in handlers_to_reset:
        _discard_inherited_handler_in_child(handler)


if hasattr(os, "register_at_fork"):
    os.register_at_fork(
        before=_at_fork_before,
        after_in_parent=_at_fork_after_in_parent,
        after_in_child=_at_fork_after_in_child,
    )


def flush_logging_runtime(timeout: float = 5.0) -> bool:
    """Deterministically flush queued log records to underlying handlers."""
    with _runtime_lock:
        listener = _active_queue_listener
    if listener is not None:
        return listener.flush(timeout=timeout)
    root_logger = logging.getLogger()
    for handler in root_logger.handlers[:]:
        with suppress(OSError):
            handler.flush()
    return True


def shutdown_logging_runtime() -> None:
    """Drain and stop the background QueueListener cleanly on process shutdown."""
    with _runtime_lock:
        _stop_active_queue_listener_locked()


def get_active_queue_listener() -> logging_handlers.FlushableQueueListener | None:
    """Return the currently running background QueueListener, if async queue mode is active."""
    with _runtime_lock:
        return _active_queue_listener


def _resolve_console_stream() -> IO[str]:
    return sys.stderr if _redirect_console_to_stderr else sys.stdout


def _retarget_console_handlers(
    handlers: Sequence[logging.Handler],
    *,
    target_stream: IO[str],
    source_streams: tuple[object, ...],
) -> None:
    seen: set[int] = set()
    for handler in handlers:
        handler_id = id(handler)
        if handler_id in seen:
            continue
        seen.add(handler_id)
        if (
            isinstance(handler, logging.StreamHandler)
            and not isinstance(handler, logging.FileHandler)
            and (handler.stream in source_streams or getattr(handler, "_riskhub_console_handler", False))
            and handler.stream is not target_stream
        ):
            handler.setStream(target_stream)
            setattr(handler, "_riskhub_console_handler", True)


def redirect_console_logs_to_stderr(*, timeout: float = 5.0) -> None:
    """Route console log output to stderr for active handlers, queued listeners, and future reconfigs."""
    global _redirect_console_to_stderr
    with _runtime_lock:
        _redirect_console_to_stderr = True
        target_stream = sys.stderr
        source_streams: tuple[object, ...] = (sys.stdout, sys.__stdout__, sys.__stderr__)
        listener = _active_queue_listener
        candidates: list[logging.Handler] = list(logging.getLogger().handlers)
        candidates.extend(_active_listener_handlers)
        if listener is not None:
            candidates.extend(listener.handlers)
        _retarget_console_handlers(
            candidates,
            target_stream=target_stream,
            source_streams=source_streams,
        )
    if listener is not None:
        listener.flush(timeout=timeout)


def reset_console_stream_override() -> None:
    """Clear any redirected console stream override so future reconfigurations default to stdout."""
    global _redirect_console_to_stderr
    with _runtime_lock:
        _redirect_console_to_stderr = False


def get_active_logging_config_runtime(
    *,
    active_config: dict[str, int | str | bool],
    log_directory: Path,
) -> dict[str, int | str | bool]:
    """Return active logging config, syncing any newly published rotation config on disk."""
    resolved_dir = log_directory.resolve()
    config_path = resolved_dir / logging_handlers.ROTATION_CONFIG_FILENAME
    current_sig = logging_handlers.stat_log_rotation_config(config_path)
    with _active_config_lock:
        last_sig = _published_rotation_config_sigs.get(resolved_dir)
        if current_sig is not None and current_sig != last_sig:
            published = logging_handlers.read_published_log_rotation_config(resolved_dir)
            if published is not None:
                active_config.update(published)
                _published_rotation_config_sigs[resolved_dir] = current_sig
        return dict(active_config)


atexit.register(shutdown_logging_runtime)


def log_settings(
    *,
    rotation_size_mb: int,
    retention_count: int,
    audit_rotation_size_mb: int,
    audit_retention_count: int,
) -> tuple[int, int, int, int]:
    return (
        rotation_size_mb * 1024 * 1024,
        retention_count,
        audit_rotation_size_mb * 1024 * 1024,
        audit_retention_count,
    )


def configure_logging_runtime(
    *,
    context_processor,
    active_config: dict[str, int | str | bool],
    log_directory: Path,
    default_app_size_mb: int,
    default_app_count: int,
    default_audit_size_mb: int,
    default_audit_count: int,
    log_level: str = "INFO",
    json_console: bool = True,
    rotation_size_mb: int | None = None,
    retention_count: int | None = None,
    app_rotation_size_mb: int | None = None,
    app_retention_count: int | None = None,
    audit_rotation_size_mb: int | None = None,
    audit_retention_count: int | None = None,
    async_queue: bool | None = None,
) -> structlog.BoundLogger:
    global _active_queue_listener, _active_listener_handlers, _active_queue_handler
    resolved_config = logging_config.resolve_logging_config(
        log_level=log_level,
        json_console=json_console,
        default_app_size_mb=default_app_size_mb,
        default_app_count=default_app_count,
        default_audit_size_mb=default_audit_size_mb,
        default_audit_count=default_audit_count,
        rotation_size_mb=rotation_size_mb,
        retention_count=retention_count,
        app_rotation_size_mb=app_rotation_size_mb,
        app_retention_count=app_retention_count,
        audit_rotation_size_mb=audit_rotation_size_mb,
        audit_retention_count=audit_retention_count,
    )

    log_directory.mkdir(parents=True, exist_ok=True)
    resolved_dir = log_directory.resolve()
    shared_processors = logging_handlers.shared_processors(context_processor)
    structlog.configure(
        processors=shared_processors + [structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    json_formatter = logging_handlers.build_json_formatter(shared_processors)
    console_formatter = logging_handlers.build_console_formatter(
        processors=shared_processors,
        json_console=resolved_config.json_console,
    )
    numeric_log_level = logging_handlers.resolve_numeric_log_level(resolved_config.log_level)

    def _on_rotation_config_synced(
        synced_values: dict[str, int],
        sig: tuple[int, int, int, int],
    ) -> None:
        with _active_config_lock:
            active_config.update(synced_values)
            _published_rotation_config_sigs[resolved_dir] = sig

    def _build_target_handlers(*, use_active_config: bool) -> list[logging.Handler]:
        if use_active_config:
            with _active_config_lock:
                app_size_bytes = int(
                    active_config.get("app_rotation_size_mb", resolved_config.app_rotation_size_mb)
                ) * 1024 * 1024
                app_count = int(active_config.get("app_retention_count", resolved_config.app_retention_count))
                audit_size_bytes = int(
                    active_config.get("audit_rotation_size_mb", resolved_config.audit_rotation_size_mb)
                ) * 1024 * 1024
                audit_count = int(active_config.get("audit_retention_count", resolved_config.audit_retention_count))
        else:
            app_size_bytes = resolved_config.app_size_bytes
            app_count = resolved_config.app_retention_count
            audit_size_bytes = resolved_config.audit_size_bytes
            audit_count = resolved_config.audit_retention_count

        built: list[logging.Handler] = []
        try:
            built.append(
                logging_handlers.build_file_handler(
                    log_file=str(log_directory / "app.json.log"),
                    size_bytes=app_size_bytes,
                    backup_count=app_count,
                    formatter=json_formatter,
                    audit=False,
                    log_level=resolved_config.log_level,
                    on_config_synced=_on_rotation_config_synced,
                )
            )
            built.append(
                logging_handlers.build_file_handler(
                    log_file=str(log_directory / "audit.json.log"),
                    size_bytes=audit_size_bytes,
                    backup_count=audit_count,
                    formatter=json_formatter,
                    audit=True,
                    log_level=resolved_config.log_level,
                    on_config_synced=_on_rotation_config_synced,
                )
            )
            console_handler = logging_handlers.build_console_handler(
                formatter=console_formatter,
                log_level=resolved_config.log_level,
            )
            setattr(console_handler, "_riskhub_console_handler", True)
            with _runtime_lock:
                console_stream = _resolve_console_stream()
            if console_handler.stream is not console_stream:
                console_handler.setStream(console_stream)
            built.append(console_handler)
            for handler in built:
                handler.addFilter(logging_handlers.PrivateRequestFilter())
        except BaseException:
            for handler in built:
                with suppress(Exception):
                    handler.close()
            raise
        return built

    target_handlers = _build_target_handlers(use_active_config=False)
    use_async = _should_use_async_queue(async_queue)

    old_listener: logging_handlers.FlushableQueueListener | None = None
    old_listener_handlers: list[logging.Handler] = []
    old_root_handlers: list[logging.Handler] = []
    new_listener: logging_handlers.FlushableQueueListener | None = None
    new_queue_handler: logging_handlers.StructlogQueueHandler | None = None

    try:
        if use_async:
            log_queue: queue.Queue[Any] = queue.Queue(maxsize=logging_handlers.DEFAULT_LOG_QUEUE_MAXSIZE)
            new_listener = logging_handlers.FlushableQueueListener(
                log_queue,
                *target_handlers,
                respect_handler_level=True,
            )
            new_listener.start()

            def _reset_queue_after_fork() -> tuple[queue.Queue[Any], tuple[logging.Handler, ...]]:
                global _active_queue_listener, _active_listener_handlers
                with _runtime_lock:
                    prev_listener = _active_queue_listener
                    prev_handlers = list(_active_listener_handlers)
                    fresh_handlers = _build_target_handlers(use_active_config=True)
                    fresh_queue: queue.Queue[Any] = queue.Queue(maxsize=logging_handlers.DEFAULT_LOG_QUEUE_MAXSIZE)
                    child_listener = logging_handlers.FlushableQueueListener(
                        fresh_queue,
                        *fresh_handlers,
                        respect_handler_level=True,
                    )
                    child_listener.start()
                    _active_queue_listener = child_listener
                    _active_listener_handlers = list(fresh_handlers)
                if prev_listener is not None:
                    _stop_listener_and_close_handlers(prev_listener, prev_handlers)
                else:
                    for prev_handler in prev_handlers:
                        _discard_inherited_handler_in_child(prev_handler)
                return fresh_queue, _select_audit_fallback_handlers(fresh_handlers)

            new_queue_handler = logging_handlers.StructlogQueueHandler(
                log_queue,
                context_processor=context_processor,
                on_fork_reset=_reset_queue_after_fork,
                fallback_handlers=_select_audit_fallback_handlers(target_handlers),
                respect_handler_level=True,
            )
            new_queue_handler.setLevel(min(numeric_log_level, logging.INFO))
            new_queue_handler.addFilter(logging_handlers.PrivateRequestFilter())
            new_root_handlers: list[logging.Handler] = [new_queue_handler]
        else:
            new_root_handlers = list(target_handlers)

        with _runtime_lock:
            if _redirect_console_to_stderr:
                _retarget_console_handlers(
                    target_handlers,
                    target_stream=sys.stderr,
                    source_streams=(sys.stdout, sys.__stdout__, sys.__stderr__),
                )
            old_listener = _active_queue_listener
            old_listener_handlers = list(_active_listener_handlers)
            root_logger = logging.getLogger()
            old_root_handlers = list(root_logger.handlers)

            # Attach NEW handlers BEFORE detaching OLD handlers and stopping OLD listener
            # to eliminate the concurrent reconfiguration log-loss window.
            for handler in new_root_handlers:
                root_logger.addHandler(handler)
            for handler in old_root_handlers:
                root_logger.removeHandler(handler)
            root_logger.setLevel(numeric_log_level)

            _active_queue_listener = new_listener
            _active_listener_handlers = list(target_handlers) if use_async else []
            _active_queue_handler = new_queue_handler

            audit_stdlib_logger = logging.getLogger("audit")
            audit_stdlib_logger.setLevel(min(numeric_log_level, logging.INFO))

            for logger_name in ["uvicorn", "uvicorn.access", "uvicorn.error"]:
                uvicorn_logger = logging.getLogger(logger_name)
                uvicorn_logger.handlers = []
                uvicorn_logger.propagate = True

            rotation_config_sig = logging_handlers.stat_log_rotation_config(
                resolved_dir / logging_handlers.ROTATION_CONFIG_FILENAME
            )
            with _active_config_lock:
                active_config.update(resolved_config.as_active_config())
                _published_rotation_config_sigs[resolved_dir] = rotation_config_sig
    except BaseException:
        if new_listener is not None:
            _stop_listener_and_close_handlers(new_listener, target_handlers)
        else:
            for handler in target_handlers:
                with suppress(Exception):
                    handler.close()
        raise

    # Drain and stop the old listener AFTER the new runtime is attached to root_logger.
    _stop_listener_and_close_handlers(old_listener, old_listener_handlers)
    old_listener_handler_ids = {id(handler) for handler in old_listener_handlers}
    for handler in old_root_handlers:
        if id(handler) not in old_listener_handler_ids:
            with suppress(Exception):
                handler.close()

    return structlog.get_logger("riskhub")


def configure_logging_from_snapshot(*, snapshot: dict[str, int | str | bool], configure) -> structlog.BoundLogger:
    return configure(
        log_level=str(snapshot["log_level"]),
        json_console=bool(snapshot["json_console"]),
        app_rotation_size_mb=int(snapshot["app_rotation_size_mb"]),
        app_retention_count=int(snapshot["app_retention_count"]),
        audit_rotation_size_mb=int(snapshot["audit_rotation_size_mb"]),
        audit_retention_count=int(snapshot["audit_retention_count"]),
    )


def reconfigure_log_rotation_runtime(
    *,
    active_config: dict[str, int | str | bool],
    configure,
    app_rotation_size_mb: int,
    app_retention_count: int,
    audit_rotation_size_mb: int,
    audit_retention_count: int,
) -> structlog.BoundLogger:
    next_config = dict(active_config)
    next_config.update(
        {
            "app_rotation_size_mb": app_rotation_size_mb,
            "app_retention_count": app_retention_count,
            "audit_rotation_size_mb": audit_rotation_size_mb,
            "audit_retention_count": audit_retention_count,
        }
    )
    return configure_logging_from_snapshot(snapshot=next_config, configure=configure)


def tail_log_file_runtime(log_path: Path, line_count: int = 100) -> tuple[list[str], int]:
    if not log_path.exists() or line_count <= 0:
        return [], 0

    lines: list[str] = []
    file_size = log_path.stat().st_size
    if file_size == 0:
        return [], 0

    chunk_size = 8192
    buffer = ""
    with open(log_path, "rb") as handle:
        remaining = file_size
        while remaining > 0 and len(lines) < line_count:
            read_size = min(chunk_size, remaining)
            remaining -= read_size
            handle.seek(remaining)
            chunk = handle.read(read_size).decode("utf-8", errors="replace")
            buffer = chunk + buffer
            while "\n" in buffer and len(lines) < line_count:
                last_newline = buffer.rfind("\n")
                if last_newline == len(buffer) - 1:
                    prev_newline = buffer.rfind("\n", 0, last_newline)
                    if prev_newline < 0:
                        break
                    line = buffer[prev_newline + 1 : last_newline]
                    buffer = buffer[: prev_newline + 1]
                else:
                    line = buffer[last_newline + 1 :]
                    buffer = buffer[: last_newline + 1]
                if line.strip():
                    lines.append(line)

    consumed_whole_file = remaining == 0
    if buffer.strip() and len(lines) < line_count:
        remaining_buffer_lines = [line for line in buffer.strip().split("\n") if line.strip()]
        remaining_buffer_lines.reverse()
        for line in remaining_buffer_lines:
            if len(lines) < line_count:
                lines.append(line)
            else:
                consumed_whole_file = False
                break
        if consumed_whole_file:
            buffer = ""
    elif buffer.strip():
        consumed_whole_file = False

    lines.reverse()
    if not lines:
        return [], 0
    if consumed_whole_file:
        return lines[-line_count:], len(lines)

    bytes_read = file_size - remaining
    parsed_bytes = max(bytes_read - len(buffer.encode("utf-8")), 1)
    avg_line_size = parsed_bytes / len(lines)
    total_estimate = max(int(file_size / avg_line_size), len(lines))
    return lines[-line_count:], total_estimate
