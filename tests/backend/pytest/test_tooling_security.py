"""Regression tests for the standard-library safeguards shared by repository tools."""

from __future__ import annotations

import configparser
import json
import os
import re
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from itertools import batched
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError, URLError
from urllib.request import Request

import pytest

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def process(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    from riskhub_tools import process

    return process


@pytest.fixture
def open_http(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    from riskhub_tools.http import open_http

    return open_http


@pytest.mark.parametrize(
    "argv",
    ["git status", b"git", [], [""], ["  "], ["-v"], ["git\0"], ["git", "a\0b"], ["git", b"status"]],
)
def test_tooling_rejects_malformed_argument_vectors(process, argv):
    with pytest.raises((TypeError, ValueError)):
        process.run(argv)


@pytest.mark.parametrize("override", ["shell", "executable", "preexec_fn", "pass_fds"])
def test_tooling_has_no_launch_overrides(process, override):
    with pytest.raises(TypeError, match=override):
        process.run([sys.executable], **{override: True})


def test_tooling_ignores_empty_and_relative_path_entries(process, monkeypatch, tmp_path):
    trusted = tmp_path / "trusted"
    trusted.mkdir()
    relative = tmp_path / "relative"
    relative.mkdir()
    monkeypatch.chdir(tmp_path)
    for folder in (tmp_path, relative, trusted):
        (folder / "test-interpreter").symlink_to(sys.executable)

    env = {"PATH": os.pathsep.join(("", ".", "relative"))}
    with pytest.raises(FileNotFoundError):
        process.run(["test-interpreter", "--version"], env=env)
    env["PATH"] += os.pathsep + str(trusted)
    completed = process.run(["test-interpreter", "--version"], env=env, check=True, capture_output=True)
    assert completed.args[0] == str(trusted / "test-interpreter")
    assert completed.stdout.startswith(b"Python ")


def test_tooling_preserves_symlink_cwd_literal_argv_and_child_exit(process, tmp_path):
    interpreter = tmp_path / "tool"
    interpreter.symlink_to(sys.executable)
    value = "one argument with spaces ; * $HOME"
    output = process.check_output(
        ["./tool", "-c", "import sys; print(sys.executable); print(sys.argv[1])", value],
        cwd=tmp_path,
        text=True,
    )
    assert output.splitlines() == [str(interpreter), value]
    with pytest.raises(subprocess.CalledProcessError) as failure:
        process.run([interpreter, "-c", "raise SystemExit(17)"], check=True)
    assert failure.value.returncode == 17


def test_audit_components_start_in_their_own_session(process, tmp_path):
    with (tmp_path / "child.log").open("w") as log:
        proc = process.spawn_audit_component("read -t 2 value || exit 0", cwd=tmp_path, log=log)
        with proc:
            assert os.getsid(proc.pid) == proc.pid
            assert proc.wait(timeout=5) == 0


@pytest.mark.parametrize(
    "target",
    [
        "file:///tmp/test",
        "data:,value",
        "ftp://example.invalid",
        "//example.invalid",
        "http://",
        "http://user@example.invalid",
        "https://example.invalid:bad",
        "https://example.invalid:65536",
        "http://example.invalid:0",
        "https://example.invalid\\path",
        "http://host name",
        Request("file:///tmp/test"),
    ],
)
def test_http_rejects_invalid_transports_and_authorities(open_http, target, monkeypatch):
    def unexpected_request(*args, **kwargs):
        pytest.fail("Invalid URL reached the network")

    monkeypatch.setattr("urllib.request.OpenerDirector.open", unexpected_request)
    with pytest.raises(URLError):
        open_http(target, timeout=1)


def test_http_does_not_follow_redirects_or_forward_credentials(open_http, monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.path, self.headers.get("Authorization")))
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/unexpected")
            else:
                self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            with open_http(f"{url}/ok", timeout=3) as response:
                assert response.status == 200
            request = Request(f"{url}/redirect", headers={"Authorization": "Test"})
            with pytest.raises(HTTPError) as error:
                open_http(request, timeout=3)
            error.value.close()
            assert error.value.code == 302
            assert requests == [("/ok", None), ("/redirect", "Test")]
        finally:
            server.shutdown()
            thread.join(timeout=3)


def test_committed_runtime_locks_match_the_process_launcher():
    # The dedicated Alpine job is path-filtered. Exercise its offline preflight
    # even when the only change was a shared tool imported by the resolver.
    subprocess.run(
        [sys.executable, "scripts/tools/runtime_dependency_lock.py", "preflight"],
        cwd=ROOT,
        check=True,
    )


def _tracked_tooling_and_application_files():
    tracked = subprocess.check_output(["git", "ls-files", "-z", "--", "*.py"], cwd=ROOT, text=True)
    return [path for path in tracked.split("\0") if path and not path.startswith(("tests/", "scripts/tools/tests/"))]


def test_bandit_review_is_limited_to_specific_operations():
    config = configparser.ConfigParser()
    config.read(ROOT / "backend/.bandit")
    assert dict(config["bandit"]) == {"targets": "app"}

    exceptions = []
    for path in _tracked_tooling_and_application_files():
        for line in (ROOT / path).read_text(encoding="utf-8").splitlines():
            if re.search(r"#\s*nosec\b", line, re.IGNORECASE):
                exceptions.append((path, line.strip()))

    launcher = "scripts/riskhub_tools/process.py"
    assert exceptions == [
        ("backend/scripts/seed_historical_quarters.py", "RNG = random.Random(20240101)  # nosec B311"),
        (launcher, "import subprocess  # nosec B404"),
        (launcher, "return subprocess.run(  # nosec B603"),
        (launcher, "return subprocess.Popen(  # nosec B603"),
    ]


def test_bandit_reports_no_findings_outside_tests():
    """Fail on missing coverage and scanner errors as well as findings of any severity."""
    files = _tracked_tooling_and_application_files()
    assert {"backend/app/main.py", "scripts/riskhub_tools/process.py"} <= set(files)
    for batch in batched(files, 200):
        scan = subprocess.run(
            [sys.executable, "-m", "bandit", "-q", "-f", "json", "--", *batch],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        report = json.loads(scan.stdout)
        assert not report["errors"]
        assert {str(Path(path)) for path in report["metrics"] if path != "_totals"} == set(batch)
        # Keep raw source and possible credential material out of CI output.
        findings = [(row["filename"], row["line_number"], row["test_id"]) for row in report["results"]]
        assert findings == []
        assert scan.returncode == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name",
    ["postgres", "riskhub", "riskhub_native_e2e_", "riskhub_native_e2e_" + "a" * 45,
     'riskhub_native_e2e_bad"name', "riskhub_test_negnet_required_12345678_unknown"],
)
async def test_scratch_database_rejects_unscoped_or_truncated_names_before_sql(name):
    from tests._postgres_databases import create_database, drop_database

    for action in (create_database, drop_database):
        with pytest.raises(ValueError, match="disposable"):
            await action(object(), name)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        "postgresql://example.invalid/riskhub_native_e2e_test",
        "postgresql://localhost/postgres",
        "postgresql://localhost/riskhub_native_e2e_test?host=example.invalid",
        "postgresql://localhost/riskhub_native_e2e_" + "a" * 45,
    ],
)
async def test_browser_database_setup_and_cleanup_share_loopback_checks(monkeypatch, url):
    monkeypatch.syspath_prepend(str(ROOT / "tests/frontend/e2e/setup"))
    import native_fixture

    def unexpected_connection(*args, **kwargs):
        pytest.fail("Unsafe fixture URL reached the database driver")

    monkeypatch.setattr(native_fixture.asyncpg, "connect", unexpected_connection)
    for action in (native_fixture.fresh_database, native_fixture.drop_browser_database):
        with pytest.raises(ValueError, match="loopback"):
            await action(url)


@pytest.mark.parametrize(
    "server",
    [
        "postgresql+asyncpg://example.invalid/postgres",
        "postgresql+asyncpg://127.0.0.1/existing",
        "postgresql+asyncpg://127.0.0.1/postgres?host=example.invalid",
        "postgresql+asyncpg://test@example.invalid@127.0.0.1/postgres",
        "postgresql+asyncpg://127.0.0.1:0/postgres",
        "postgresql+asyncpg://127.0.0.1/postgres#other",
        "postgresql+asyncpg://127.0.0.1/postgres\n",
    ],
)
def test_plugin_browser_trial_rejects_unscoped_database_urls(monkeypatch, server):
    monkeypatch.syspath_prepend(str(ROOT / "tests/frontend/e2e/setup"))
    import native_plugin_trial

    with pytest.raises(ValueError):
        native_plugin_trial.database_url(server)


@pytest.mark.asyncio
@pytest.mark.parametrize("created", [False, True])
async def test_plugin_trial_cleans_only_its_own_database_even_when_initialization_fails(
    tmp_path, monkeypatch, created,
):
    import argparse
    import asyncio
    from contextlib import ExitStack

    monkeypatch.syspath_prepend(str(ROOT / "tests/frontend/e2e/setup"))
    import native_fixture
    import native_plugin_trial

    server = "postgresql+asyncpg://trial@127.0.0.1:5432/postgres"
    url = native_plugin_trial.database_url(server)
    assert native_fixture.browser_database(url)[1].startswith("riskhub_native_e2e_plugin_")
    assert url != native_plugin_trial.database_url(server)
    removed = []

    async def create(target):
        assert target == url
        if not created:
            raise ValueError("Database already exists")

    async def drop(target):
        removed.append(target)

    def fail_before_manifest(*args):
        raise OSError("Fixture setup interrupted")

    monkeypatch.setattr(native_fixture, "fresh_database", create)
    monkeypatch.setattr(native_fixture, "drop_browser_database", drop)
    monkeypatch.setattr(native_fixture, "private_json", fail_before_manifest)
    options = argparse.Namespace(root=tmp_path / "trial", database_url=url, redis_url="redis://127.0.0.1/1",
                                 public_url="http://127.0.0.1:19455", mfa_policy="required")

    def initialize():
        with ExitStack() as cleanup:
            native_fixture.prepare(options, database_cleanup=cleanup)

    with pytest.raises(OSError if created else ValueError):
        await asyncio.to_thread(initialize)
    assert removed == ([url] if created else [])


def test_plugin_trial_reports_only_source_locations_on_browser_failure(tmp_path, monkeypatch, capsys):
    monkeypatch.syspath_prepend(str(ROOT / "tests/frontend/e2e/setup"))
    import native_plugin_trial

    def browser_error(args, **options):
        assert options["stdout"] == subprocess.PIPE
        assert options["stderr"] == subprocess.STDOUT
        assert options["env"]["RISKHUB_PLUGIN_LOGS"] == str(tmp_path / "release/backend/logs")
        return subprocess.CompletedProcess(
            args, 1, "Sensitive page snapshot at native-plugin.trial.ts:124:42\n"
            "Another sensitive line at native_browser_helpers.ts:15:2\n"
            "Repeat at native-plugin.trial.ts:124:42",
        )

    monkeypatch.setattr(native_plugin_trial.subprocess, "run", browser_error)
    with pytest.raises(RuntimeError) as failure:
        native_plugin_trial.run_browser(tmp_path, tmp_path / "release")
    assert str(failure.value) == (
        "Browser assertions failed at native-plugin.trial.ts:124:42, native_browser_helpers.ts:15:2"
    )
    assert capsys.readouterr() == ("", "")


def test_native_fixture_uses_only_private_application_settings(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "tests/frontend/e2e/setup"))
    import native_fixture

    path = tmp_path / "environment.json"
    values = dict.fromkeys(native_fixture.FIXTURE_KEYS, "fixture")
    values["LOCAL_MFA_POLICY"] = "required"
    native_fixture.private_json(path, values)
    monkeypatch.setenv("UVICORN_HOST", "unexpected.invalid")
    settings = native_fixture.server_environment(tmp_path, 18002, "optional")
    assert settings["UVICORN_PORT"] == "18002"
    assert "UVICORN_HOST" not in settings
    assert settings["LOCAL_MFA_POLICY"] == "optional"
    assert json.loads(path.read_text()) == values

    for port in (0, 65536):
        with pytest.raises(ValueError, match="port"):
            native_fixture.server_environment(tmp_path, port)
    path.chmod(0o644)
    with pytest.raises(ValueError, match="0600"):
        native_fixture.server_environment(tmp_path, 18002)
    path.chmod(0o600)
    path.write_text(json.dumps(values | {"PYTHONPATH": "untrusted"}))
    with pytest.raises(ValueError, match="settings"):
        native_fixture.server_environment(tmp_path, 18002)


@pytest.mark.parametrize("name", ["*.example.com", ".example.com", "example.com:443", "first second", "invalid..name"])
def test_frontend_preflight_rejects_bad_names_before_installation(tmp_path, name):
    config = tmp_path / "frontend.env"
    config.write_text(f"SERVER_NAME={name}\nFRONTEND_HOST_PORT=18080\nFRONTEND_CONTAINER_PORT=80\n")
    result = subprocess.run(
        [
            "bash",
            "-c",
            'source scripts/prod/lib/common.sh; source scripts/prod/lib/preflight.sh; preflight_frontend_env "$1"',
            "preflight",
            str(config),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "SERVER_NAME" in result.stderr
