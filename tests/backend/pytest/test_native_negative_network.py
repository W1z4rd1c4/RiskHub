"""Native deployments make zero Microsoft identity/Graph connection attempts (#208, ADR-019 §5).

One lane per ``LOCAL_MFA_POLICY`` boots real non-debug processes with the complete
secure native profile and drives the journeys release parity requires: startup
(migrations, installation binding, candidate preflight, a TLS API process with the
full scheduler), onboarding (bootstrap and enrollment), login, refresh, admin,
status, recovery (password reset, key-material verification) and doctor (operator
diagnostics). Every process runs under ``_native_egress_recorder.py``: a CPython
audit hook that records each resolver lookup and socket connection and refuses
Microsoft identity/Graph names and any destination other than the internal
PostgreSQL, Redis and SMTP dependencies.

With ``NATIVE_NEGATIVE_NETWORK_RUNTIME_IMAGE`` and ``NATIVE_NEGATIVE_NETWORK_DBTASKS_IMAGE``
the processes run inside those backend images (``target=docker``, lane
``custom-docker-<policy>``); otherwise they run with this interpreter
(``target=process``, lane ``custom-process-<policy>``, which release parity does not
accept for its Docker lanes). Each run writes
``tests/results/identity-negative-network/<lane>.json`` in the interface that
``scripts/security/release_parity_audit/identity_lanes.py`` consumes; see
docs/security/identity-local-credentials.md#negative-network-evidence. Without
PostgreSQL (``TEST_DATABASE_URL``) and Redis (``TEST_REDIS_URL``) the lane records
``INFRA_BLOCKED`` and skips; it never reports PASS without running.
"""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import importlib
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import pytest

from tests.backend.pytest._native_egress_recorder import MICROSOFT_IDENTITY_SUFFIXES, is_microsoft_identity_host

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / "backend"
RECORDER = Path(__file__).with_name("_native_egress_recorder.py")
if str(ROOT / "scripts/security") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts/security"))
LANES = importlib.import_module("release_parity_audit.identity_lanes")
JOURNEYS: tuple[str, ...] = (
    "startup", "onboarding", "login", "refresh", "admin", "status", "recovery", "doctor",
)
POLICIES = ("required", "optional")
PASSWORD = "Negative network acceptance passphrase 58!"
RESET_PASSWORD = "Negative network reset passphrase 31!"
# Entra code paths whose outbound URLs define the checked Microsoft hosts.
ENTRA_SOURCES = (
    "app/services/sso_token_service.py",
    "app/services/_graph_directory/auth.py",
    "app/services/_graph_directory/transport.py",
    "app/api/v1/endpoints/auth/config.py",
)
# Browser MSAL and consumer-account endpoints that no backend constant names.
MSAL_BROWSER_HOSTS = ("login.live.com", "aadcdn.msauth.net", "aadcdn.msftauth.net", "graph.windows.net")
RUNTIME_IMAGE = os.environ.get("NATIVE_NEGATIVE_NETWORK_RUNTIME_IMAGE", "")
DBTASKS_IMAGE = os.environ.get("NATIVE_NEGATIVE_NETWORK_DBTASKS_IMAGE", "")
TARGET = "docker" if RUNTIME_IMAGE and DBTASKS_IMAGE else "process"
CONTAINER_RECORDER = "/opt/riskhub-egress/recorder.py"
# Release parity requires exactly these journeys; keep the two lists identical.
assert set(JOURNEYS) == set(LANES.NEGATIVE_NETWORK_REQUIRED_JOURNEYS)


def lane_id(policy: str) -> str:
    return f"custom-{TARGET}-{policy}"


def results_dir() -> Path:
    return Path(os.environ.get("NATIVE_NEGATIVE_NETWORK_RESULTS_DIR", ROOT / LANES.DEFAULT_NEGATIVE_NETWORK_RESULTS))


def entra_code_hosts() -> set[str]:
    hosts: set[str] = set()
    for relative in ENTRA_SOURCES:
        hosts.update(re.findall(r"https://([a-z0-9.-]+\.[a-z]{2,})", (BACKEND / relative).read_text()))
    try:
        from msal.authority import WELL_KNOWN_AUTHORITY_HOSTS, WELL_KNOWN_B2C_HOSTS
    except ImportError:  # pragma: no cover - msal is a pinned backend dependency
        return hosts
    return hosts | set(WELL_KNOWN_AUTHORITY_HOSTS) | set(WELL_KNOWN_B2C_HOSTS)


def blocked_hosts() -> list[str]:
    exact = entra_code_hosts() | set(MSAL_BROWSER_HOSTS)
    return sorted(exact) + [f"*.{suffix}" for suffix in MICROSOFT_IDENTITY_SUFFIXES]


def git_sha() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True, timeout=10
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return os.environ.get("GITHUB_SHA", "unknown")


def build_result(
    policy: str,
    *,
    status: str,
    journeys: list[str],
    attempts: list[dict],
    exit_code: int,
    reason: str | None = None,
    **extra: object,
) -> dict:
    """The release-parity negative-network result (``riskhub.identity-negative-network.v1``)."""
    payload = {
        "schema": LANES.NEGATIVE_NETWORK_SCHEMA,
        "lane": lane_id(policy),
        "method": "custom",
        "target": TARGET,
        "mfa_policy": policy,
        "candidate_git_sha": git_sha(),
        "status": status,
        "microsoft_identity_connection_attempts": sum(1 for item in attempts if item["violation"] == "microsoft"),
        "exit_code": exit_code,
        "blocked_hosts": blocked_hosts(),
        "journeys": journeys,
        "command": f"pytest tests/backend/pytest/test_native_negative_network.py -k {policy}",
        "attempts": attempts,
        "generated_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        **extra,
    }
    if reason:
        payload["reason"] = reason
    return payload


def write_result(policy: str, **fields) -> dict:
    payload = build_result(policy, **fields)
    path = results_dir() / f"{payload['lane']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    return payload


def test_checked_hosts_cover_every_entra_endpoint():
    """The recorder's suffix policy matches every host the Entra code and MSAL can contact."""
    exact = entra_code_hosts() | set(MSAL_BROWSER_HOSTS)
    assert {"login.microsoftonline.com", "graph.microsoft.com"} <= exact
    assert [host for host in exact if not is_microsoft_identity_host(host)] == []
    assert not is_microsoft_identity_host("localhost")
    assert not is_microsoft_identity_host("notmicrosoft.com")


@pytest.mark.parametrize("policy", POLICIES)
def test_result_file_matches_the_release_parity_interface(tmp_path, monkeypatch, policy):
    """A completed docker-target run is accepted by the release-parity lane evaluator."""
    monkeypatch.setenv("NATIVE_NEGATIVE_NETWORK_RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(sys.modules[__name__], "TARGET", "docker")
    write_result(policy, status="PASS", journeys=list(JOURNEYS), attempts=[], exit_code=0)
    lane = LANES.lane_by_id(f"custom-docker-{policy}")
    assert LANES.evaluate_negative_network_result(lane, tmp_path, git_sha()).status == "PASS"
    blocked = [{"violation": "microsoft", "host": "login.microsoftonline.com"}]
    write_result(policy, status="FAIL", journeys=list(JOURNEYS), attempts=blocked, exit_code=0)
    assert LANES.evaluate_negative_network_result(lane, tmp_path, git_sha()).status == "FAIL"


def _run_probe(tmp_path: Path, script: str) -> tuple[subprocess.CompletedProcess, list[dict]]:
    probe, log = tmp_path / "probe.py", tmp_path / "probe.jsonl"
    probe.write_text(script)
    result = subprocess.run(
        [sys.executable, str(RECORDER), "--log", str(log), "--", "-s", str(probe)],
        cwd=BACKEND,
        env={"PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    return result, [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def test_recorder_detects_and_blocks_microsoft_resolution_and_external_connections(tmp_path):
    """Self-test: an injected Microsoft call or raw external connect is recorded and refused."""
    result, events = _run_probe(
        tmp_path,
        "import socket, urllib.request\n"
        "outcomes = []\n"
        "for call in (\n"
        "    lambda: socket.create_connection(('login.microsoftonline.com', 443), timeout=2),\n"
        "    lambda: urllib.request.urlopen('https://graph.microsoft.com/v1.0/me', timeout=2),\n"
        "    lambda: socket.create_connection(('192.0.2.10', 443), timeout=2),\n"
        "):\n"
        "    try:\n"
        "        call()\n"
        "        outcomes.append('connected')\n"
        "    except OSError:\n"
        "        outcomes.append('refused')\n"
        "print(','.join(outcomes))\n",
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "refused,refused,refused"
    violations = [(event["host"], event["violation"]) for event in events if event["violation"]]
    assert ("login.microsoftonline.com", "microsoft") in violations
    assert ("graph.microsoft.com", "microsoft") in violations
    assert ("192.0.2.10", "external") in violations


# --- full native lane -------------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _write_private(path: Path, payload: str | bytes) -> str:
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(payload.encode() if isinstance(payload, str) else payload)
    return str(path)


def _native_files(directory: Path) -> dict[str, str]:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    directory.mkdir(mode=0o700)
    keyring = {
        "version": 1,
        "purposes": {
            purpose: {"active": "v1", "keys": {"v1": base64.b64encode(secrets.token_bytes(32)).decode()}}
            for purpose in ("delivery", "totp", "action")
        },
    }
    approvers = {
        "version": 1,
        "approvers": [
            {
                "id": f"approver-{index}",
                "name": f"Negative-network approver {index}",
                "public_key": base64.b64encode(Ed25519PrivateKey.generate().public_key().public_bytes_raw()).decode(),
            }
            for index in (1, 2)
        ],
    }
    return {
        "keyring": _write_private(directory / "local_auth_keyring", json.dumps(keyring)),
        "approvers": _write_private(directory / "local_recovery_approvers", json.dumps(approvers)),
        "smtp_password": _write_private(directory / "local_smtp_password", "negative-network-mail-secret\n"),
    }


def _tls_files(directory: Path) -> tuple[str, str]:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = dt.datetime.now(dt.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(hours=2))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    key_path = _write_private(
        directory / "tls.key",
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ),
    )
    cert_path = directory / "tls.crt"
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    return key_path, str(cert_path)


class NativeLane:
    """One non-debug native installation whose processes all run under the egress recorder."""

    def __init__(self, root: Path, policy: str, database_url: str, redis_url: str) -> None:
        self.root, self.policy = root, policy
        self.log = root / "egress.jsonl"
        self.log.touch(mode=0o600)
        self.port = _free_port()
        self.origin = f"https://localhost:{self.port}"
        files = _native_files(root / "secrets")
        self.tls_key, self.tls_cert = _tls_files(root)
        (root / "handoff").mkdir(mode=0o700)
        database, redis = urlsplit(database_url), urlsplit(redis_url)
        self.database_url = database_url
        self.internal = {
            "postgres": (database.hostname or "localhost", database.port or 5432),
            "redis": (redis.hostname or "localhost", redis.port or 6379),
            "smtp": ("localhost", _free_port()),  # closed: delivery is attempted, never connected
        }
        self.settings = {
            "DATABASE_URL": database_url,
            "REDIS_URL": redis_url,
            "SECRET_KEY": secrets.token_urlsafe(48),
            "DEBUG": "false",
            "MOCK_AUTH_ENABLED": "false",
            "AUTH_MODE": "password",
            "DIRECTORY_PROVIDER": "none",
            "LOCAL_MFA_POLICY": policy,
            "PUBLIC_URL": self.origin,
            "CORS_ORIGINS": json.dumps([self.origin]),
            "ALLOWED_HOSTS": json.dumps(["localhost"]),
            "LOCAL_AUTH_KEYRING_FILE": files["keyring"],
            "LOCAL_RECOVERY_APPROVERS_FILE": files["approvers"],
            "LOCAL_SMTP_HOST": self.internal["smtp"][0],
            "LOCAL_SMTP_PORT": str(self.internal["smtp"][1]),
            "LOCAL_SMTP_SECURITY": "starttls",
            "LOCAL_SMTP_SENDER": "riskhub@example.com",
            "LOCAL_SMTP_USERNAME": "riskhub",
            "LOCAL_SMTP_PASSWORD_FILE": files["smtp_password"],
            "LOCAL_SMTP_TIMEOUT_SECONDS": "2",
            "REFRESH_TOKEN_MIGRATION_GRACE": "false",
            "ACCESS_TOKEN_EXPIRE_MINUTES": "30",
            "PLATFORM_ADMIN_ACCESS_TOKEN_EXPIRE_MINUTES": "15",
            "ENABLE_SCHEDULER": "true",
            "API_WORKERS": "1",
        }
        self.server: subprocess.Popen | None = None
        self.container = f"riskhub-negnet-{policy}-{uuid4().hex[:8]}"
        self.journeys: list[str] = []

    def phase(self, name: str) -> None:
        with self.log.open("a") as stream:
            stream.write(json.dumps({"phase": name, "at": time.time()}) + "\n")
        self.journeys.append(name)

    def command(self, image: str, *args: str, detached_name: str | None = None) -> tuple[list[str], dict]:
        """argv and environment for one recorded process; secrets travel only in the environment."""
        allow = [option for host, _ in self.internal.values() for option in ("--allow", host)]
        recorded = ["--log", str(self.log), *allow, "--", "-m", *args]
        if TARGET == "process":
            env = {"PATH": os.environ.get("PATH", ""), "HOME": str(self.root), "LANG": "C.UTF-8",
                   "PYTHONDONTWRITEBYTECODE": "1", **self.settings}
            return [sys.executable, str(RECORDER), *recorded], env
        docker = ["docker", "run", "--rm", "--network", "host", "--user", f"{os.getuid()}:{os.getgid()}",
                  "--entrypoint", "python", "--tmpfs", "/app/logs:rw,mode=1777",
                  "-v", f"{RECORDER}:{CONTAINER_RECORDER}:ro", "-v", f"{self.root}:{self.root}",
                  "-e", "HOME=/tmp", "-e", "PYTHONUSERBASE=/home/riskhub/.local"]
        if detached_name:
            docker += ["--name", detached_name]
        for name in self.settings:
            docker += ["-e", name]
        env = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "/tmp"), **self.settings}
        return [*docker, image, CONTAINER_RECORDER, *recorded], env

    def run(self, image: str, *args: str) -> str:
        argv, env = self.command(image, *args)
        result = subprocess.run(argv, cwd=BACKEND, env=env, capture_output=True, text=True, timeout=300)
        assert result.returncode == 0, f"{args[0]} failed: {result.stderr[-2000:]}"
        return result.stdout

    def start(self) -> None:
        argv, env = self.command(
            RUNTIME_IMAGE,
            "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(self.port), "--loop", "asyncio",
            "--ssl-keyfile", self.tls_key, "--ssl-certfile", self.tls_cert,
            detached_name=self.container,
        )
        output = (self.root / "server.log").open("w")
        self.server = subprocess.Popen(argv, cwd=BACKEND, env=env, stdout=output, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 120
        with self.client() as client:
            while time.monotonic() < deadline:
                assert self.server.poll() is None, (self.root / "server.log").read_text()[-3000:]
                try:
                    if client.get("/api/v1/readyz").status_code == 200:
                        return
                except httpx.TransportError:
                    pass
                time.sleep(0.5)
        raise AssertionError("native API did not become ready: " + (self.root / "server.log").read_text()[-3000:])

    def stop(self) -> None:
        if self.server is None or self.server.poll() is not None:
            return
        if TARGET == "docker":
            subprocess.run(["docker", "stop", "-t", "30", self.container], capture_output=True, timeout=60)
        else:
            self.server.terminate()
        try:
            self.server.wait(timeout=45)
        except subprocess.TimeoutExpired:
            self.server.kill()
            self.server.wait(timeout=10)

    def client(self) -> httpx.Client:
        return httpx.Client(
            base_url=self.origin,
            verify=ssl.create_default_context(cafile=self.tls_cert),
            trust_env=False,
            headers={"Origin": self.origin, "Referer": self.origin + "/"},
            timeout=30,
        )

    def events(self) -> tuple[list[dict], list[dict]]:
        phase, records = "startup", []
        for line in self.log.read_text().splitlines():
            entry = json.loads(line)
            if "phase" in entry:
                phase = entry["phase"]
                continue
            records.append({**entry, "phase": phase})
        violations = [
            {key: entry.get(key) for key in ("phase", "event", "host", "port", "violation", "process")}
            for entry in records
            if entry["violation"]
        ]
        return records, violations

    def wait_for_connect(self, port: int, *, process: str, timeout: float = 30) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            records, _ = self.events()
            if any(entry["event"] == "connect" and entry["port"] == port and entry["process"] == process
                   for entry in records):
                return
            time.sleep(0.5)
        raise AssertionError(f"{process} made no connection to internal port {port}")

    def scheduler_jobs(self) -> list[str]:
        for line in (self.root / "server.log").read_text().splitlines():
            if '"scheduler_started"' in line:
                return list(json.loads(line[line.index("{"):])["registered_job_ids"])
        raise AssertionError("scheduler did not start in the API process")

    async def reset_link(self, email: str) -> str:
        """Read the queued reset link as the mail relay would receive it (test-only mailbox)."""
        import asyncpg

        from app.services._local_auth.keys import LocalKeyring

        connection = await asyncpg.connect(self.database_url.replace("postgresql+asyncpg://", "postgresql://", 1))
        try:
            row = await connection.fetchrow(
                "SELECT d.* FROM local_auth_deliveries d JOIN local_auth_grants g ON g.id=d.grant_id "
                "JOIN users u ON u.id=d.user_id WHERE lower(u.email)=lower($1) AND g.purpose='reset' "
                "AND g.consumed_at IS NULL AND d.ciphertext IS NOT NULL ORDER BY d.created_at DESC LIMIT 1",
                email,
            )
        finally:
            await connection.close()
        assert row is not None, "no queued reset delivery"
        payload = json.loads(
            LocalKeyring.load(self.settings["LOCAL_AUTH_KEYRING_FILE"]).decrypt(
                "delivery", row["key_id"], row["ciphertext"],
                [row["installation_id"], str(row["user_id"]), row["id"], row["grant_id"]],
            )
        )
        assert payload["kind"] == "reset"
        return payload["credential"]


def _csrf(client: httpx.Client) -> None:
    assert client.get("/api/v1/auth/csrf").status_code in {200, 204}
    client.headers["X-CSRF-Token"] = client.cookies.get("riskhub_csrf_token")


def _login(lane: NativeLane, client: httpx.Client, email: str, password: str, backup: str | None) -> None:
    client.headers.pop("Authorization", None)
    _csrf(client)
    login = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    if login.status_code == 429:  # shared per-source window (5/min); wait it out once
        time.sleep(min(int(login.json().get("retry_after", 60)), 61) + 1)
        _csrf(client)
        login = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    if lane.policy == "required":
        assert login.status_code == 202 and login.json()["status"] == "mfa_required", login.text
        login = client.post(
            "/api/v1/auth/local/mfa/verify",
            json={"challenge": login.json()["challenge"], "code": backup, "method": "recovery_code"},
        )
    assert login.status_code == 200, login.text
    client.headers["Authorization"] = "Bearer " + login.json()["access_token"]
    client.headers["X-CSRF-Token"] = client.cookies.get("riskhub_csrf_token")
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200 and me.json()["email"] == email, me.text


def _enroll(lane: NativeLane, client: httpx.Client, credential: str) -> list[str]:
    import pyotp

    _csrf(client)
    started = client.post("/api/v1/auth/local/enrollment/start", json={"grant": credential, "password": PASSWORD})
    assert started.status_code == 202, started.text
    if lane.policy == "optional":
        assert started.json()["status"] == "completed", started.text
        return []
    setup = client.post("/api/v1/auth/local/mfa/setup", json={"challenge": started.json()["challenge"]})
    assert setup.status_code == 200, setup.text
    code = pyotp.parse_uri(setup.json()["provisioning_uri"]).now()
    confirmed = client.post(
        "/api/v1/auth/local/mfa/confirm", json={"challenge": setup.json()["challenge"], "code": code}
    )
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()["recovery_codes"]


def _drive_native_journey(lane: NativeLane) -> dict:
    from app.services._identity_restore.admission import RESTORE_CONTRACT_VERSION

    admin = "native-admin@example.com"
    lane.phase("startup")
    lane.run(DBTASKS_IMAGE, "alembic", "upgrade", "head")
    lane.run(DBTASKS_IMAGE, "scripts.identity_installation", "initialize", "--maintenance-confirmed",
             "--source", "negative-network")
    lane.run(DBTASKS_IMAGE, "scripts.identity_preflight", "--restore-contract", str(RESTORE_CONTRACT_VERSION))
    lane.start()
    with lane.client() as client:
        config = client.get("/api/v1/auth/config").json()
        assert config["identity"]["mode"] == "native" and config["sso"]["enabled"] is False, config
        assert config["local_mfa_policy"] == lane.policy

        lane.phase("onboarding")
        lane.run(
            DBTASKS_IMAGE, "scripts.bootstrap_local_users", "--maintenance-confirmed", "start",
            "--admin-email", admin, "--cro-email", "native-cro@example.com",
            "--admin-file", str(lane.root / "handoff/admin.json"), "--cro-file", str(lane.root / "handoff/cro.json"),
        )
        codes = _enroll(lane, client, json.loads((lane.root / "handoff/admin.json").read_text())["credential"])

        lane.phase("login")
        _login(lane, client, admin, PASSWORD, codes[0] if codes else None)

        lane.phase("refresh")
        refreshed = client.post("/api/v1/auth/refresh")
        assert refreshed.status_code == 200, refreshed.text
        client.headers["Authorization"] = "Bearer " + refreshed.json()["access_token"]
        assert client.get("/api/v1/auth/me").status_code == 200

        lane.phase("admin")
        _csrf(client)
        invited = client.post(
            "/api/v1/users/invitations", json={"email": "native-colleague@example.com", "name": "Native colleague"}
        )
        assert invited.status_code == 202, invited.text
        colleague = invited.json()["user_id"]
        resent = client.post(
            f"/api/v1/users/{colleague}/invitations/resend", json={"reason": "INC-208: negative-network check"}
        )
        assert resent.status_code == 202, resent.text
        assert client.get("/api/v1/users").status_code == 200
        assert client.get("/api/v1/admin/sessions").status_code == 200

        lane.phase("status")
        for path in ("/api/v1/livez", "/api/v1/readyz", "/api/v1/health", "/api/v1/auth/local/account",
                     f"/api/v1/users/{colleague}/local-auth/status", "/api/v1/admin/health"):
            response = client.get(path)
            assert response.status_code == 200, f"{path}: {response.text}"
        # Unrelated scheduler/outbox work stays functional: the invitation delivery
        # reaches the internal SMTP relay (closed here) from the API process.
        lane.wait_for_connect(lane.internal["smtp"][1], process="uvicorn")

        lane.phase("recovery")
        _csrf(client)
        requested = client.post("/api/v1/auth/local/password/reset/request", json={"email": admin})
        assert requested.status_code == 202, requested.text
        completed = client.post(
            "/api/v1/auth/local/password/reset/complete",
            json={"grant": asyncio.run(lane.reset_link(admin)), "password": RESET_PASSWORD},
        )
        assert completed.status_code == 200, completed.text
        assert client.get("/api/v1/auth/me").status_code == 401  # the reset revoked the old session
        _login(lane, client, admin, RESET_PASSWORD, codes[1] if codes else None)  # MFA retained
    lane.stop()
    lane.run(DBTASKS_IMAGE, "scripts.local_auth_keys", "--maintenance-confirmed", "verify")
    jobs = lane.scheduler_jobs()
    assert "outbox_dispatch" in jobs and not {"ad_deprovision_check", "sso_jwks_refresh"} & set(jobs), jobs

    lane.phase("doctor")
    doctor = json.loads(lane.run(RUNTIME_IMAGE, "app.services.identity_diagnostics").strip().splitlines()[-1])
    probed = json.loads(
        lane.run(RUNTIME_IMAGE, "app.services.identity_diagnostics", "--probe-mail").strip().splitlines()[-1]
    )
    assert doctor["auth_mode"] == "password" and doctor["external_directory"] == "not_applicable", doctor
    assert doctor["release_admission"] == "available", doctor
    assert doctor["security"] == "available", doctor
    return {"release_admission": doctor["release_admission"], "doctor_delivery": probed.get("delivery"),
            "scheduler_jobs": jobs}


async def _database(admin_url: str, name: str, *, drop: bool = False) -> None:
    import asyncpg

    connection = await asyncpg.connect(admin_url)
    try:
        if drop:
            await connection.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        else:
            await connection.execute(f'CREATE DATABASE "{name}"')
    finally:
        await connection.close()


@pytest.mark.postgres
@pytest.mark.parametrize("policy", POLICIES)
def test_native_lane_makes_zero_microsoft_identity_connection_attempts(tmp_path, policy):
    database_url, redis_url = os.environ.get("TEST_DATABASE_URL", ""), os.environ.get("TEST_REDIS_URL", "")
    if not database_url.startswith("postgresql") or not redis_url:
        reason = "TEST_DATABASE_URL (PostgreSQL) and TEST_REDIS_URL are required"
        write_result(policy, status="INFRA_BLOCKED", journeys=[], attempts=[], exit_code=1, reason=reason)
        pytest.skip(reason)
    from sqlalchemy.engine import make_url

    seed = make_url(database_url)
    name = f"{seed.database}_negnet_{policy}_{uuid4().hex[:8]}"
    admin_url = seed.set(drivername="postgresql", database="postgres").render_as_string(hide_password=False)
    lane_url = seed.set(drivername="postgresql+asyncpg", database=name).render_as_string(hide_password=False)
    root = tmp_path.resolve() / "lane"
    root.mkdir(mode=0o700)
    asyncio.run(_database(admin_url, name))
    lane = NativeLane(root, policy, lane_url, redis_url)
    try:
        summary = _drive_native_journey(lane)
    except BaseException as exc:
        lane.stop()
        _, attempts = lane.events()
        write_result(policy, status="FAIL", journeys=lane.journeys, attempts=attempts, exit_code=1,
                     reason=f"journey did not complete: {type(exc).__name__}")
        raise
    finally:
        asyncio.run(_database(admin_url, name, drop=True))
    records, attempts = lane.events()
    destinations = sorted({f"{entry['host']}:{entry['port']}" for entry in records if entry["event"] == "connect"})
    payload = write_result(
        policy,
        status="FAIL" if attempts else "PASS",
        journeys=lane.journeys,
        attempts=attempts,
        exit_code=0,
        reason="egress outside the internal dependencies was attempted" if attempts else None,
        internal_destinations=destinations,
        observed_events=len(records),
        recorder="CPython audit hook (resolver, connect, sendto); asyncio event loop",
        images={"runtime": RUNTIME_IMAGE, "dbtasks": DBTASKS_IMAGE} if TARGET == "docker" else None,
        **summary,
    )
    # Non-vacuity: the recorder observed the internal PostgreSQL, Redis and SMTP traffic.
    seen_ports = {entry["port"] for entry in records if entry["event"] == "connect"}
    assert {lane.internal[key][1] for key in ("postgres", "redis", "smtp")} <= seen_ports, destinations
    assert lane.journeys == list(JOURNEYS)
    assert attempts == [], json.dumps(payload["attempts"], indent=2)
