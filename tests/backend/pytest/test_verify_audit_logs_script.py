"""Tests for the verify_audit_logs.py verification script."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

# Add backend scripts directory to path for import
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "backend" / "scripts"))
from verify_audit_logs import verify_audit_log, verify_log_separation

SCRIPT = Path(__file__).resolve().parents[3] / "backend" / "scripts" / "verify_audit_logs.py"


def _entry(logger: str, event: str = "login") -> str:
    return (
        json.dumps(
            {
                "timestamp": "2024-01-01T12:00:00+00:00",
                "level": "info",
                "event": event,
                "logger": logger,
                "request_id": "req-1",
            }
        )
        + "\n"
    )


NO_LOGGER_LINE = '{"timestamp": "2024-01-01T12:00:00+00:00", "level": "info", "event": "login", "request_id": "r"}'


class TestVerifyAuditLog:
    """Tests for the verify_audit_log function."""

    @pytest.mark.parametrize("line", ["[1]", "1", '"audit"', "null"])
    def test_json_line_that_is_not_an_object_is_an_error(self, tmp_path, line):
        log_file = tmp_path / "audit.json.log"
        log_file.write_text(_entry("audit") + line + "\n")

        result = verify_audit_log(log_file)

        assert result.lines_verified == 2
        assert result.error_messages == ["Line 2: Not a JSON object"]

    @pytest.mark.parametrize(
        ("line", "problem"),
        [
            (b"\xff\xfe{}", "Not valid UTF-8"),
            (b"[" * 100_000, "Invalid JSON - nested too deeply"),
            (b'{"n": ' + b"1" * 5_000 + b"}", "Invalid JSON - "),
        ],
        ids=["invalid-utf8", "deep-nesting", "integer-past-digit-limit"],
    )
    def test_unparseable_line_is_an_error_not_a_crash(self, tmp_path, line, problem):
        log_file = tmp_path / "audit.json.log"
        log_file.write_bytes(_entry("audit").encode() + line + b"\n" + _entry("audit").encode())

        result = verify_audit_log(log_file)

        assert result.lines_verified == 3
        assert len(result.error_messages) == 1
        assert result.error_messages[0].startswith(f"Line 2: {problem}")

    def test_leading_bom_is_ignored(self, tmp_path):
        log_file = tmp_path / "audit.json.log"
        log_file.write_text("\ufeff" + _entry("audit") + "\ufeff" + _entry("audit.activity"), encoding="utf-8")

        result = verify_audit_log(log_file)

        assert result.passed, result.error_messages
        assert result.lines_verified == 2

    def test_non_string_logger_is_an_invalid_logger(self, tmp_path):
        log_file = tmp_path / "audit.json.log"
        log_file.write_text(_entry("audit").replace('"logger": "audit"', '"logger": 5'))

        result = verify_audit_log(log_file)

        assert result.error_messages == ["Line 1: Invalid logger for audit log: '5' (expected 'audit' or 'audit.*')"]

    def test_valid_audit_log_passes(self, tmp_path):
        """Test that a valid audit log passes verification."""
        log_file = tmp_path / "audit.json.log"
        log_file.write_text(
            "\n".join(
                [
                    json.dumps(
                        {
                            "timestamp": "2024-01-01T12:00:00+00:00",
                            "level": "info",
                            "event": "login",
                            "logger": "audit",
                            "request_id": "req-123",
                        }
                    ),
                    json.dumps(
                        {
                            "timestamp": "2024-01-01T12:01:00+00:00",
                            "level": "info",
                            "event": "create",
                            "logger": "audit.activity",
                            "request_id": "req-456",
                            "user_id": 1,
                            "client_ip": "127.0.0.1",
                        }
                    ),
                ]
            )
            + "\n"
        )

        result = verify_audit_log(log_file)
        assert result.passed
        assert result.errors == 0
        assert result.lines_verified == 2

    def test_malformed_json_fails(self, tmp_path):
        """Test that malformed JSON causes error."""
        log_file = tmp_path / "bad.json.log"
        # Good lines have all required fields, only middle line is invalid JSON
        good_line_1 = json.dumps(
            {
                "timestamp": "2024-01-01T12:00:00Z",
                "level": "info",
                "event": "good1",
                "logger": "audit",
                "request_id": "1",
            }
        )
        good_line_2 = json.dumps(
            {
                "timestamp": "2024-01-01T12:01:00Z",
                "level": "info",
                "event": "good2",
                "logger": "audit",
                "request_id": "2",
            }
        )
        log_file.write_text(f"{good_line_1}\n" "not valid json\n" f"{good_line_2}\n")

        result = verify_audit_log(log_file, enforce_logger=True)
        assert not result.passed
        # Only the malformed line should cause an error
        assert result.errors == 1
        assert "Invalid JSON" in result.error_messages[0]

    def test_missing_required_fields_fails(self, tmp_path):
        """Test that missing required fields cause error."""
        log_file = tmp_path / "incomplete.json.log"
        log_file.write_text(
            json.dumps(
                {
                    "level": "info",
                    # Missing: timestamp, event, logger
                }
            )
            + "\n"
        )

        result = verify_audit_log(log_file, enforce_logger=False)
        assert not result.passed
        assert result.errors == 1
        assert "Missing required fields" in result.error_messages[0]

    def test_wrong_logger_fails_when_enforced(self, tmp_path):
        """Test that non-audit logger fails when enforcement is on."""
        log_file = tmp_path / "wrong_logger.json.log"
        log_file.write_text(
            json.dumps(
                {
                    "timestamp": "2024-01-01T12:00:00+00:00",
                    "level": "info",
                    "event": "test",
                    "logger": "app.main",  # Wrong logger for audit log
                    "request_id": "req-123",
                }
            )
            + "\n"
        )

        result = verify_audit_log(log_file, enforce_logger=True)
        assert not result.passed
        assert result.errors == 1
        assert "Invalid logger for audit log" in result.error_messages[0]

    def test_logger_prefix_accepted(self, tmp_path):
        """Test that audit.* logger names are accepted."""
        log_file = tmp_path / "prefixed.json.log"
        log_file.write_text(
            json.dumps(
                {
                    "timestamp": "2024-01-01T12:00:00+00:00",
                    "level": "info",
                    "event": "test",
                    "logger": "audit.activity",
                    "request_id": "req-123",
                }
            )
            + "\n"
        )

        result = verify_audit_log(log_file, enforce_logger=True)
        assert result.passed

    def test_secret_pattern_triggers_warning(self, tmp_path):
        """Test that potential secrets trigger warnings."""
        log_file = tmp_path / "secrets.json.log"
        log_file.write_text(
            json.dumps(
                {
                    "timestamp": "2024-01-01T12:00:00+00:00",
                    "level": "info",
                    "event": "test",
                    "logger": "audit",
                    "password": "supersecret123",  # Should trigger warning
                }
            )
            + "\n"
        )

        result = verify_audit_log(log_file, check_secrets=True)
        assert result.warnings >= 1
        assert any("password" in msg for msg in result.warning_messages)

    def test_nonexistent_file_returns_error(self, tmp_path):
        """Test that nonexistent file returns error result."""
        result = verify_audit_log(tmp_path / "nonexistent.log")
        assert not result.passed
        assert result.errors == 1
        assert "not found" in result.error_messages[0].lower()

    def test_missing_context_fields_warn(self, tmp_path):
        """Test that missing context fields trigger warnings."""
        log_file = tmp_path / "no_context.json.log"
        log_file.write_text(
            json.dumps(
                {
                    "timestamp": "2024-01-01T12:00:00+00:00",
                    "level": "info",
                    "event": "test",
                    "logger": "audit",
                    # Missing: request_id
                }
            )
            + "\n"
        )

        result = verify_audit_log(log_file)
        # Should pass (warnings don't fail)
        assert result.passed
        assert result.warnings >= 1


class TestLogSeparation:
    """Tests for log separation verification."""

    def test_clean_separation_passes(self, tmp_path):
        """Test that properly separated logs pass."""
        app_log = tmp_path / "app.json.log"
        audit_log = tmp_path / "audit.json.log"

        app_log.write_text(
            json.dumps(
                {
                    "timestamp": "2024-01-01T12:00:00+00:00",
                    "level": "info",
                    "event": "request",
                    "logger": "app.main",  # Non-audit logger
                }
            )
            + "\n"
        )

        audit_log.write_text(
            json.dumps({"timestamp": "2024-01-01T12:00:00+00:00", "level": "info", "event": "login", "logger": "audit"})
            + "\n"
        )

        result = verify_log_separation(app_log, audit_log)
        assert result.passed
        assert result.errors == 0

    def test_audit_in_app_log_fails(self, tmp_path):
        """Test that audit entries in app log fail separation check."""
        app_log = tmp_path / "app.json.log"
        audit_log = tmp_path / "audit.json.log"

        # App log contains audit logger entry (violation!)
        app_log.write_text(
            json.dumps(
                {
                    "timestamp": "2024-01-01T12:00:00+00:00",
                    "level": "info",
                    "event": "login",
                    "logger": "audit",  # Wrong! Should only be in audit log
                }
            )
            + "\n"
        )

        audit_log.write_text("")

        result = verify_log_separation(app_log, audit_log)
        assert not result.passed
        assert result.errors >= 1
        assert "separation violation" in result.error_messages[0].lower()

    def test_non_audit_entry_in_audit_log_fails(self, tmp_path):
        """The audit log side of the separation: only audit loggers may write there."""
        app_log = tmp_path / "app.json.log"
        audit_log = tmp_path / "audit.json.log"
        app_log.write_text(_entry("app.main", "request"))
        audit_log.write_text(_entry("audit") + _entry("app.main", "request"))

        result = verify_log_separation(app_log, audit_log)

        assert not result.passed
        assert result.lines_verified == 3
        assert result.error_messages == [
            "Audit log line 2: Contains non-audit logger entry 'app.main' (separation violation)"
        ]

    @pytest.mark.parametrize(
        "line",
        [NO_LOGGER_LINE, "[1]", '{"logger": null}', '{"logger": 5}', "{not json"],
        ids=["missing-logger", "non-object", "null-logger", "non-string-logger", "invalid-json"],
    )
    def test_line_without_a_string_logger_is_not_a_separation_violation(self, tmp_path, line):
        """Malformed lines are verify_audit_log's errors (exit 1), not separation violations."""
        app_log = tmp_path / "app.json.log"
        audit_log = tmp_path / "audit.json.log"
        app_log.write_text(_entry("app.main", "request") + line + "\n")
        audit_log.write_text(_entry("audit") + line + "\n")

        result = verify_log_separation(app_log, audit_log)

        assert result.passed, result.error_messages
        assert result.lines_verified == 4
        # The app log has no schema contract: its malformed line is a warning, not an error.
        assert len(result.warning_messages) == 1
        assert result.warning_messages[0].startswith("App log line 2: ")

    def test_audit_log_is_checked_without_an_app_log(self, tmp_path):
        audit_log = tmp_path / "audit.json.log"
        audit_log.write_text(_entry("uvicorn.access", "request"))

        result = verify_log_separation(tmp_path / "missing-app.json.log", audit_log)

        assert not result.passed
        assert result.error_messages == [
            "Audit log line 1: Contains non-audit logger entry 'uvicorn.access' (separation violation)"
        ]


class TestDefaultLogsExitCode:
    """The script's documented exit codes: 0 pass, 1 errors, 2 separation violation."""

    @staticmethod
    def _run(
        tmp_path: Path, *, app_log: str | bytes | None, audit_log: str | bytes | None
    ) -> subprocess.CompletedProcess[str]:
        # The script verifies <script dir>/../logs, so run a copy beside seeded logs.
        scripts_dir = tmp_path / "scripts"
        logs_dir = tmp_path / "logs"
        scripts_dir.mkdir()
        logs_dir.mkdir()
        shutil.copy(SCRIPT, scripts_dir / SCRIPT.name)
        for name, content in (("app.json.log", app_log), ("audit.json.log", audit_log)):
            if content is not None:
                (logs_dir / name).write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        return subprocess.run(
            [sys.executable, str(scripts_dir / SCRIPT.name)],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    @pytest.mark.parametrize(
        ("app_log", "audit_log", "exit_code"),
        [
            (_entry("app.main", "request"), _entry("audit"), 0),
            (_entry("app.main", "request"), _entry("audit") + "{not json\n", 1),
            (_entry("audit"), _entry("audit"), 2),
            (_entry("app.main", "request"), _entry("app.main", "request"), 2),
            (None, _entry("app.main", "request"), 2),
            (_entry("app.main", "request"), _entry("audit") + NO_LOGGER_LINE + "\n", 1),
            (_entry("app.main", "request"), _entry("audit") + "[1]\n", 1),
        ],
        ids=[
            "clean",
            "invalid-json",
            "audit-in-app-log",
            "app-in-audit-log",
            "app-in-audit-log-no-app-log",
            "missing-logger",
            "non-object",
        ],
    )
    def test_exit_code(self, tmp_path, app_log, audit_log, exit_code):
        result = self._run(tmp_path, app_log=app_log, audit_log=audit_log)
        assert result.returncode == exit_code, result.stdout + result.stderr
        assert "Traceback" not in result.stderr

    @pytest.mark.parametrize(
        ("app_log", "audit_log", "exit_code", "reported"),
        [
            (_entry("app.main") + "{not json\n", _entry("audit"), 0, "App log line 2: Invalid JSON"),
            ("\ufeff" + _entry("audit"), _entry("audit"), 2, "App log line 1: Contains audit logger entry"),
            (_entry("audit").rstrip("\n") + " trailing\n", _entry("audit"), 0, "App log line 1: Invalid JSON"),
            (NO_LOGGER_LINE + "\n", _entry("audit"), 0, "App log line 1: No string 'logger' field"),
            (_entry("audit"), None, 2, "App log line 1: Contains audit logger entry"),
            (_entry("app.main"), "\ufeff" + _entry("audit"), 0, "Status: PASS"),
            (b"\xff\xfe{}\n", _entry("audit"), 0, "App log line 1: Not valid UTF-8"),
            (_entry("app.main"), _entry("audit").encode() + b"\xff\xfe{}\n", 1, "Line 2: Not valid UTF-8"),
            ("[" * 100_000 + "\n", _entry("audit"), 0, "App log line 1: Invalid JSON - nested too deeply"),
            (_entry("app.main"), _entry("audit") + "[" * 100_000 + "\n", 1, "Line 2: Invalid JSON - nested too deeply"),
        ],
        ids=[
            "invalid-json-in-app-log",
            "bom-audit-entry-in-app-log",
            "trailing-garbage-audit-entry-in-app-log",
            "missing-logger-in-app-log",
            "audit-in-app-log-without-audit-log",
            "bom-in-audit-log",
            "invalid-utf8-in-app-log",
            "invalid-utf8-in-audit-log",
            "deep-nesting-in-app-log",
            "deep-nesting-in-audit-log",
        ],
    )
    def test_malformed_lines_are_reported_without_a_traceback(self, tmp_path, app_log, audit_log, exit_code, reported):
        """Malformed audit-log lines are errors (exit 1); malformed app-log lines are warnings."""
        result = self._run(tmp_path, app_log=app_log, audit_log=audit_log)
        assert result.returncode == exit_code, result.stdout + result.stderr
        assert "Traceback" not in result.stderr
        assert reported in result.stdout


class TestLogRotationConfig:
    """Tests for log rotation configuration."""

    def test_configure_logging_applies_rotation(self):
        """Test that configure_logging applies rotation settings."""
        import logging

        from app.core.logging import configure_logging

        # Call with explicit settings
        configure_logging(app_rotation_size_mb=5, app_retention_count=3)

        # Check root logger handlers
        root_logger = logging.getLogger()
        rotating_handlers = [h for h in root_logger.handlers if isinstance(h, logging.handlers.RotatingFileHandler)]

        # Should have at least app and audit handlers
        assert len(rotating_handlers) >= 2

        # Check app.json.log handler specifically
        app_handler = next((h for h in rotating_handlers if "app.json.log" in str(h.baseFilename)), None)
        assert app_handler is not None, "App log handler should exist"
        assert app_handler.maxBytes == 5 * 1024 * 1024  # 5MB
        assert app_handler.backupCount == 3
