"""Run the native browser acceptance specs for one LOCAL_MFA_POLICY (#208).

Each spec gets a fresh fixture from ``native_fixture.py prepare`` (its own
``riskhub_native_e2e_*`` database and protected directory); the API runs from
``native_fixture.py serve`` and one Vite dev server proxies to it. Specs listed in
``SPEC_OWNED_BACKEND`` start and restart the API themselves to change policy.

Example (from the repository root, Node 24 on PATH, backend interpreter)::

    python tests/frontend/e2e/setup/native_acceptance.py --mfa-policy required \\
      --database-url postgresql+asyncpg://riskhub:riskhub_test@localhost:5432/postgres \\
      --redis-url redis://localhost:6379/14 --work-root /tmp/riskhub-native-acceptance-required

The database URL names only the server; fixture database names are generated.
Databases and directories of a passing run are removed; a failing run keeps them.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import asyncpg
from native_fixture import ROOT

SETUP = Path(__file__).resolve().parent
FRONTEND = ROOT / "frontend"
SPECS = ("native-account", "native-admin", "native-sessions", "native-policy-transition")
SPEC_OWNED_BACKEND = {"native-policy-transition"}


def wait_for(url: str, timeout: float, process: subprocess.Popen | None = None) -> None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            raise RuntimeError(f"{url} owner exited with {process.returncode}")
        try:
            with opener.open(url, timeout=5) as response:
                if response.status < 500:
                    return
        except OSError:
            pass
        time.sleep(0.5)
    raise RuntimeError(f"{url} did not become ready")


def ensure_free(port: int) -> None:
    import socket

    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            raise RuntimeError(f"Port {port} is already in use; stop the stale server or choose another port")


def stop(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    os.killpg(process.pid, signal.SIGTERM)
    try:
        process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=10)


async def drop_database(server_url: str, name: str) -> None:
    parsed = urlsplit(server_url.replace("postgresql+asyncpg://", "postgresql://", 1))
    connection = await asyncpg.connect(urlunsplit(parsed._replace(path="/postgres")))
    try:
        await connection.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    finally:
        await connection.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mfa-policy", choices=["required", "optional"], required=True)
    parser.add_argument("--database-url", required=True, help="Loopback PostgreSQL server URL; database part ignored")
    parser.add_argument("--redis-url", required=True, help="Isolated loopback Redis database")
    parser.add_argument("--work-root", required=True, help="New directory for fixtures and logs")
    parser.add_argument("--frontend-port", type=int, default=15175)
    parser.add_argument("--backend-port", type=int, default=18002)
    parser.add_argument("--spec", action="append", choices=SPECS, help="Run only these specs (repeatable)")
    parser.add_argument("--results-dir", default=str(ROOT / "tests/results/identity-negative-network"))
    args = parser.parse_args()

    ensure_free(args.frontend_port)
    ensure_free(args.backend_port)
    work = Path(args.work_root).resolve()
    work.mkdir(mode=0o700, parents=True, exist_ok=False)
    run_id = f"{args.mfa_policy[:3]}_{secrets.token_hex(4)}"
    public_url = f"http://localhost:{args.frontend_port}"
    backend_url = f"http://localhost:{args.backend_port}"
    results = Path(args.results_dir).resolve()
    results.mkdir(parents=True, exist_ok=True)
    (results / f"native-browser-{args.mfa_policy}.json").unlink(missing_ok=True)
    environment = os.environ | {"NO_PROXY": "localhost,127.0.0.1", "no_proxy": "localhost,127.0.0.1"}
    outcomes: dict[str, int] = {}
    databases: list[str] = []
    # Log handles stay open while their process runs and close once it is stopped.
    with (work / "vite.log").open("w") as vite_log:
        vite = subprocess.Popen(
            ["npm", "run", "dev", "--", "--host", "127.0.0.1", "--port", str(args.frontend_port), "--strictPort"],
            cwd=FRONTEND,
            env=environment | {"VITE_DEV_API_TARGET": backend_url},
            stdout=vite_log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            wait_for(public_url + "/", 120, vite)
            for spec in args.spec or SPECS:
                name = f"riskhub_native_e2e_{run_id}_{re.sub(r'[^a-z0-9]', '_', spec)}"
                database_url = urlunsplit(urlsplit(args.database_url)._replace(path=f"/{name}"))
                fixture = work / spec
                databases.append(name)
                subprocess.run(
                    [sys.executable, str(SETUP / "native_fixture.py"), "prepare", "--root", str(fixture),
                     "--database-url", database_url, "--redis-url", args.redis_url,
                     "--public-url", public_url, "--mfa-policy", args.mfa_policy],
                    check=True,
                )
                with ExitStack() as spec_logs:
                    backend = None
                    ensure_free(args.backend_port)
                    if spec not in SPEC_OWNED_BACKEND:
                        backend = subprocess.Popen(
                            [sys.executable, str(SETUP / "native_fixture.py"), "serve", "--root", str(fixture),
                             "--port", str(args.backend_port)],
                            stdout=spec_logs.enter_context((work / f"{spec}-api.log").open("w")),
                            stderr=subprocess.STDOUT,
                            start_new_session=True,
                        )
                        wait_for(backend_url + "/api/v1/auth/config", 90, backend)
                    try:
                        outcomes[spec] = subprocess.run(
                            ["npx", "playwright", "test", "-c", "playwright.native.config.ts",
                             f"../tests/frontend/e2e/{spec}.spec.ts", "--project=ci", "--workers=1", "--retries=0",
                             f"--output={work / 'playwright' / spec}"],
                            cwd=FRONTEND,
                            env=environment | {
                                "FRONTEND_URL": public_url,
                                "BACKEND_URL": backend_url,
                                "NATIVE_E2E_ROOT": str(fixture),
                                "NATIVE_E2E_PYTHON": sys.executable,
                                "NATIVE_E2E_HANDOFF": str(fixture / "handoff/admin.json"),
                                "NATIVE_E2E_SERVE_PORT": str(args.backend_port),
                                "NATIVE_E2E_RESULTS_DIR": str(results),
                            },
                        ).returncode
                    finally:
                        stop(backend)
        finally:
            stop(vite)
    specs = {spec: "PASS" if rc == 0 else "FAIL" for spec, rc in outcomes.items()}
    summary = {"mfa_policy": args.mfa_policy, "specs": specs}
    print(json.dumps(summary, sort_keys=True))
    passed = len(outcomes) == len(args.spec or SPECS) and not any(outcomes.values())
    if passed:
        for name in databases:
            asyncio.run(drop_database(args.database_url, name))
        shutil.rmtree(work)
    else:
        print(f"Kept fixtures and logs for diagnosis in {work}", file=sys.stderr)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
