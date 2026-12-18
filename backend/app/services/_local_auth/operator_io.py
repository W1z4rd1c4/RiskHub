"""Keep machine-readable operator results separate from retained audit logging."""

from app.core.logging_runtime import redirect_console_logs_to_stderr


def route_console_logs_to_stderr() -> None:
    redirect_console_logs_to_stderr()
