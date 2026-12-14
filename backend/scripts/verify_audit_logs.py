#!/usr/bin/env python3
"""
Verification script for RiskHub Audit Logs.
Ensures log entries are valid JSON, contain required SIEM fields, don't leak secrets,
and validates separation invariants (audit loggers write only to the audit log, and
the audit log holds only audit loggers).

Lines are read as UTF-8; a leading byte-order mark on a line is ignored.

Exit codes:
  0 - All checks pass (malformed app-log lines are warnings)
  1 - Errors found in the audit log (invalid UTF-8 or JSON, JSON nested too deeply,
      a line that is not a JSON object, missing required fields, a non-string logger)
      and no separation violation
  2 - Separation violation (an audit logger's entry in the app log, or another
      logger's entry in the audit log); takes precedence over 1
"""

import json
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Required fields for SIEM ingestion
REQUIRED_FIELDS = ["timestamp", "level", "event", "logger"]
# Fields that are expected for authenticated requests (warning if absent)
CONTEXT_FIELDS = ["request_id"]

# Patterns that might indicate leaked secrets (scoped to avoid false positives)
SECRET_PATTERNS = [
    (re.compile(r'"password"\s*:\s*"[^"]+?"', re.I), "password field"),
    (re.compile(r'"access_token"\s*:\s*"[^"]+?"', re.I), "access_token field"),
    (re.compile(r'"secret_key"\s*:\s*"[^"]+?"', re.I), "secret_key field"),
    (re.compile(r'"hashed_password"\s*:\s*"[^"]+?"', re.I), "hashed_password field"),
]


def _is_audit_logger(logger_name: str) -> bool:
    return logger_name == "audit" or logger_name.startswith("audit.")


@dataclass
class VerificationResult:
    """Results from log verification."""

    lines_verified: int = 0
    errors: int = 0
    warnings: int = 0
    error_messages: list[str] = field(default_factory=list)
    warning_messages: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.errors == 0


def _lines(log_path: Path) -> Iterator[tuple[int, str | None]]:
    """Yield (line number, text) for each non-blank line, without a leading UTF-8 BOM.

    The text is None for a line that is not valid UTF-8.
    """
    with open(log_path, "rb") as f:
        for line_num, raw in enumerate(f, 1):
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                yield line_num, None
                continue
            text = text.lstrip("\ufeff").strip()
            if text:
                yield line_num, text


NOT_UTF8 = "Not valid UTF-8"


def _parse(text: str) -> tuple[dict[str, Any] | None, str | None]:
    """Return (object, None) for a line holding one JSON object, else (None, the problem)."""
    try:
        data = json.loads(text)
    except RecursionError:
        return None, "Invalid JSON - nested too deeply"
    except ValueError as e:  # json.JSONDecodeError, or an integer literal past Python's digit limit
        return None, f"Invalid JSON - {e}"
    if not isinstance(data, dict):
        return None, "Not a JSON object"
    return data, None


def verify_audit_log(
    log_path: Path,
    *,
    enforce_logger: bool = True,
    check_secrets: bool = True,
) -> VerificationResult:
    """
    Verify an audit log file for SIEM compliance.

    Args:
        log_path: Path to the log file
        enforce_logger: If True, require logger to be 'audit' or 'audit.*'
        check_secrets: If True, scan for potential secret leakage

    Returns:
        VerificationResult with counts and messages
    """
    result = VerificationResult()

    if not log_path.exists():
        result.errors += 1
        result.error_messages.append(f"Log file not found: {log_path}")
        return result

    for line_num, line in _lines(log_path):
        result.lines_verified += 1

        # Check that the line is valid UTF-8 holding one JSON object
        if line is None:
            result.errors += 1
            result.error_messages.append(f"Line {line_num}: {NOT_UTF8}")
            continue
        data, problem = _parse(line)
        if data is None:
            result.errors += 1
            result.error_messages.append(f"Line {line_num}: {problem}")
            continue

        # Check required fields
        missing_required = [f for f in REQUIRED_FIELDS if f not in data]
        if missing_required:
            result.errors += 1
            result.error_messages.append(f"Line {line_num}: Missing required fields: {missing_required}")

        # Check context fields (warning only)
        missing_context = [f for f in CONTEXT_FIELDS if f not in data]
        if missing_context:
            result.warnings += 1
            result.warning_messages.append(f"Line {line_num}: Missing context fields: {missing_context}")

        # Enforce audit logger name
        if enforce_logger:
            logger_name = data.get("logger", "")
            if not isinstance(logger_name, str) or not _is_audit_logger(logger_name):
                result.errors += 1
                result.error_messages.append(
                    f"Line {line_num}: Invalid logger for audit log: '{logger_name}' "
                    "(expected 'audit' or 'audit.*')"
                )

        # Check for secrets
        if check_secrets:
            for pattern, secret_type in SECRET_PATTERNS:
                if pattern.search(line):
                    result.warnings += 1
                    result.warning_messages.append(f"Line {line_num}: Potential secret detected ({secret_type})")

    return result


def _logger_names(log_path: Path) -> Iterator[tuple[int, str | None, str | None]]:
    """Yield (line number, logger name, problem) for each non-blank line.

    The name is None, and the problem says why, when the line is not valid UTF-8
    holding a JSON object with a string ``logger`` (invalid UTF-8 or JSON, JSON nested
    too deeply, a non-object value, or a missing or non-string ``logger``). A leading
    UTF-8 BOM is removed first, so it cannot hide an entry.
    """
    if not log_path.exists():
        return
    for line_num, line in _lines(log_path):
        if line is None:
            yield line_num, None, NOT_UTF8
            continue
        data, problem = _parse(line)
        if data is None:
            yield line_num, None, problem
            continue
        logger_name = data.get("logger")
        if isinstance(logger_name, str):
            yield line_num, logger_name, None
        else:
            yield line_num, None, "No string 'logger' field"


def verify_log_separation(
    app_log_path: Path,
    audit_log_path: Path,
) -> VerificationResult:
    """
    Verify that audit logger entries appear only in the audit log, and that the
    audit log holds only audit logger entries.

    Malformed lines (see _logger_names) are never separation violations. In the
    audit log they are skipped here, because verify_audit_log reports them as errors
    (exit 1). The app log has no schema contract, so each malformed app-log line is a
    warning, with its line number, and does not fail the check.

    Args:
        app_log_path: Path to the app log file
        audit_log_path: Path to the audit log file

    Returns:
        VerificationResult with separation violations as errors
    """
    result = VerificationResult()

    for line_num, logger_name, problem in _logger_names(app_log_path):
        result.lines_verified += 1
        if logger_name is None:
            result.warnings += 1
            result.warning_messages.append(f"App log line {line_num}: {problem} (not checked for separation)")
        elif _is_audit_logger(logger_name):
            result.errors += 1
            result.error_messages.append(f"App log line {line_num}: Contains audit logger entry (separation violation)")

    for line_num, logger_name, _problem in _logger_names(audit_log_path):
        result.lines_verified += 1
        if logger_name is not None and not _is_audit_logger(logger_name):
            result.errors += 1
            result.error_messages.append(
                f"Audit log line {line_num}: Contains non-audit logger entry '{logger_name}' (separation violation)"
            )

    return result


def print_result(result: VerificationResult, label: str = ""):
    """Print verification result summary."""
    print(f"\n{'=' * 50}")
    if label:
        print(f"Results for: {label}")
    print(f"Lines verified: {result.lines_verified}")
    print(f"Errors: {result.errors}")
    print(f"Warnings: {result.warnings}")

    if result.error_messages:
        print("\nErrors:")
        for msg in result.error_messages[:10]:  # Limit output
            print(f"  ✗ {msg}")
        if len(result.error_messages) > 10:
            print(f"  ... and {len(result.error_messages) - 10} more errors")

    if result.warning_messages:
        print("\nWarnings:")
        for msg in result.warning_messages[:5]:  # Limit output
            print(f"  ⚠ {msg}")
        if len(result.warning_messages) > 5:
            print(f"  ... and {len(result.warning_messages) - 5} more warnings")

    print(f"\nStatus: {'PASS' if result.passed else 'FAIL'}")


def main():
    """Run verification on default log paths or CLI-specified path."""
    log_dir = Path(__file__).parent.parent / "logs"

    if len(sys.argv) > 1:
        # Verify specific file
        log_file = Path(sys.argv[1])
        is_audit = "audit" in log_file.name.lower()
        result = verify_audit_log(log_file, enforce_logger=is_audit)
        print_result(result, str(log_file))
        sys.exit(0 if result.passed else 1)

    # Verify both log files
    audit_log = log_dir / "audit.json.log"
    app_log = log_dir / "app.json.log"

    exit_code = 0

    # Verify audit log
    if audit_log.exists():
        result = verify_audit_log(audit_log, enforce_logger=True)
        print_result(result, "Audit Log")
        if not result.passed:
            exit_code = 1
    else:
        print(f"\n⚠ Audit log not found: {audit_log}")

    # Verify separation
    if app_log.exists() or audit_log.exists():
        sep_result = verify_log_separation(app_log, audit_log)
        print_result(sep_result, "Log Separation Check")
        if not sep_result.passed:
            exit_code = 2

    sys.exit(exit_code)


if __name__ == "__main__":
    main()
