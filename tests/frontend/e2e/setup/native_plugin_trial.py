"""Rehearse both native MFA policies against a verified Linux build on an isolated Linux test machine.

Requires TEST_DATABASE_URL on 127.0.0.1, the backend test interpreter, built browser
dependencies and local images. No account, external target or real client key is accepted.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit, urlunsplit

import asyncpg
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from native_acceptance import FRONTEND, ensure_free, stop, wait_for
from native_fixture import ROOT, prepare, private_json, server_environment

ORIGIN = "https://127.0.0.1:19455"
API = "127.0.0.1:18359"
DOCKER = ["docker", "--host=unix:///var/run/docker.sock"]


def unpack(bundle: Path, sha256: str, temp: Path) -> tuple[Path, str]:
    from release_bundle import extract_archive, validate_archive

    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    archive = validate_archive(bundle, sha256)
    extract_archive(bundle, sha256, temp, archive.version)
    release = temp / archive.root
    manifest = json.loads((release / "manifest.json").read_text())
    marker = (release / "backend/app/integrations/mcp/candidate.txt").read_text().strip()
    if revision != marker or revision != manifest["git_commit"]:
        raise ValueError("Both bundle markers must match HEAD")
    return release, revision


def database_url(server: str) -> str:
    url = urlsplit(server)
    if (
        url.scheme != "postgresql+asyncpg"
        or url.hostname != "127.0.0.1"
        or url.port == 0
        or url.netloc.count("@") > 1
        or urlunsplit(url) != server
        or url.query
        or url.fragment
        or url.path != "/postgres"
    ):
        raise ValueError("Use a loopback TEST_DATABASE_URL ending in /postgres")
    return urlunsplit(url._replace(path="/riskhub_native_e2e_plugin_" + secrets.token_hex(12)))


async def installation_id(database: str) -> str:
    connection = await asyncpg.connect(database.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        return str(await connection.fetchval("SELECT installation_id FROM installation_identity WHERE id=1"))
    finally:
        await connection.close()


def register(root: Path, revision: str, database: str, required: bool) -> dict[str, str]:
    from app.integrations.mcp.registration import Evidence, Registration
    from scripts.mcp_release import authorize

    issuer = Ed25519PrivateKey.generate()
    interaction = Ed25519PrivateKey.generate()
    secret = secrets.token_urlsafe(48)
    identity = asyncio.run(installation_id(database))
    pending = dict.fromkeys(Evidence.model_fields, "pending")
    config = Registration.model_validate_json(
        json.dumps(
            {
                "schema_version": 1,
                "installation_id": identity,
                "issuer": ORIGIN,
                "resource": ORIGIN + "/mcp",
                "client_id": "isolated-trial",
                "workspace": "BrowserTrial",
                "callback": ORIGIN + "/_private-callback",
                "client_secret_sha256": hashlib.sha256(secret.encode()).hexdigest(),
                "interaction_key": interaction.public_key().public_bytes_raw().hex(),
                "chatgpt": pending | {"reference": "trial-chatgpt"},
                "codex": pending | {"reference": "trial-codex"},
            }
        )
    )
    signed = authorize(config, revision, issuer, rehearsal=True, bundle=None, artifacts=None)
    private_json(root / "registration.json", signed.model_dump(mode="json"))
    private_json(
        root / "trial-client.json",
        {
            "required": required,
            "secret": secret,
            "interaction": interaction.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ).decode(),
        },
    )
    return {
        "MCP_REGISTRATION_FILE": str(root / "registration.json"),
        "MCP_RELEASE_PUBLIC_KEY": issuer.public_key().public_bytes_raw().hex(),
        "MCP_REHEARSAL_INSTALLATION_ID": identity,
    }


def image_id(name: str) -> str:
    identifier = subprocess.check_output(
        [*DOCKER, "image", "inspect", "--format={{.Id}}", "--", name], text=True
    ).strip()
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", identifier):
        raise ValueError("A local image is required")
    return identifier


def container(stack: ExitStack, image: str, command: list[str], mounts: list[str]) -> None:
    identifier = subprocess.check_output(
        [
            *DOCKER,
            "run",
            "--pull=never",
            "--rm",
            "--detach",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--network=host",
            "--user",
            f"{os.getuid()}:{os.getgid()}",
            "--tmpfs=/tmp:rw,noexec,nosuid,size=24m,mode=1777",
            *mounts,
            "--entrypoint",
            command[0],
            image,
            *command[1:],
        ],
        text=True,
    ).strip()
    if not re.fullmatch("[0-9a-f]{64}", identifier):
        raise RuntimeError("Unexpected local container ID")
    stack.callback(
        subprocess.run,
        [*DOCKER, "stop", "--time=3", identifier],
        stdout=subprocess.DEVNULL,
        check=True,
    )


def proxy(stack: ExitStack, root: Path, release: Path, image: str) -> None:
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=127.0.0.1",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            "test.key",
            "-out",
            "test.crt",
        ],
        cwd=root,
        check=True,
        stderr=subprocess.DEVNULL,
    )
    (root / "nginx.conf").write_text("""
events { }
pid /tmp/trial.pid;
error_log stderr crit;
http {
    include /etc/nginx/mime.types;
    default_type application/octet-stream;
    access_log off;
    client_body_temp_path /tmp/client-body;
    proxy_temp_path /tmp/proxy;
    fastcgi_temp_path /tmp/fastcgi;
    uwsgi_temp_path /tmp/uwsgi;
    scgi_temp_path /tmp/scgi;
    ssl_certificate /etc/nginx/test.crt;
    ssl_certificate_key /etc/nginx/test.key;
    include /etc/nginx/site.conf;
}
""")
    template = (release / "deploy/templates/linux/nginx-site.conf.tmpl").read_text()
    site = (
        template.replace("__FRONTEND_BIND_PORT__", "127.0.0.1:19455 ssl")
        .replace("__FRONTEND_ROOT__", "/usr/share/nginx/html")
        .replace("__BACKEND_UPSTREAM__", API)
        .replace("__SERVER_NAME__", "127.0.0.1")
    )
    (root / "site.conf").write_text(site)
    mounts = [
        f"--volume={root / file}:/etc/nginx/{file}:ro" for file in ("site.conf", "nginx.conf", "test.key", "test.crt")
    ]
    mounts.append(f"--volume={release / 'frontend/dist'}:/usr/share/nginx/html:ro")
    container(stack, image, ["nginx", "-g", "daemon off;"], mounts)


def run_browser(root: Path, release: Path) -> None:
    result = subprocess.run(
        [
            str(FRONTEND / "node_modules/.bin/playwright"),
            "test",
            "--project=ci",
            "--workers=1",
            "--config=playwright.plugin.config.ts",
            "--output",
            str(root / "test-results"),
        ],
        env=dict(
            os.environ,
            RISKHUB_PLUGIN_TRIAL=str(root),
            RISKHUB_PLUGIN_LOGS=str(release / "backend/logs"),
        ),
        cwd=FRONTEND,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
        timeout=200,
    )
    if result.returncode:
        # Playwright call logs and page snapshots may contain credentials. Emit source locations only.
        locations = re.findall(r"(?:native-plugin.trial|native_browser_helpers)\.ts:\d+:\d+", result.stdout)
        raise RuntimeError("Browser assertions failed at " + ", ".join(dict.fromkeys(locations)))


def trial(
    root: Path,
    release: Path,
    runtime: Path,
    revision: str,
    server: str,
    policy: str,
    redis: str,
) -> None:
    database = database_url(server)
    with ExitStack() as stack:
        ensure_free(18359)
        ensure_free(16359)
        container(
            stack,
            redis,
            [
                "redis-server",
                "--bind",
                "127.0.0.1",
                "--port",
                "16359",
                "--save",
                "",
                "--appendonly",
                "no",
            ],
            ["--tmpfs=/data:rw,noexec,nosuid,size=24m,mode=1777"],
        )
        prepare(
            argparse.Namespace(
                root=root, database_url=database, redis_url="redis://127.0.0.1:16359/1",
                public_url=ORIGIN.replace("https:", "http:"), mfa_policy=policy,
            ),
            database_cleanup=stack,
        )

        smtp = root / "smtp"
        smtp.write_text(secrets.token_urlsafe(32))
        environment = server_environment(root, 18359, policy)
        environment.update(register(root, revision, database, policy == "required"))
        environment.update(
            DEBUG="false",
            ALLOWED_HOSTS=json.dumps(["127.0.0.1", "localhost"]),
            CORS_ORIGINS=json.dumps([ORIGIN]),
            PUBLIC_URL=ORIGIN,
            TRUSTED_PROXIES=json.dumps(["127.0.0.1"]),
            LOCAL_SMTP_USERNAME="trial",
            LOCAL_SMTP_PASSWORD_FILE=str(smtp),
            ACCESS_TOKEN_EXPIRE_MINUTES="30",
            PLATFORM_ADMIN_ACCESS_TOKEN_EXPIRE_MINUTES="15",
        )
        log = stack.enter_context((root / "server.log").open("xb"))
        api = subprocess.Popen(
            [
                str(runtime),
                "-m",
                "uvicorn",
                "app.main:app",
                "--no-access-log",
                "--host",
                "127.0.0.1",
                "--port",
                "18359",
            ],
            cwd=release / "backend",
            env=environment,
            start_new_session=True,
            stdout=log,
            stderr=log,
        )
        stack.callback(stop, api)
        wait_for(f"http://{API}/api/v1/readyz", 90, api)
        run_browser(root, release)
    print(
        f"Passed {policy} MFA, OAuth, permission checks, review, retry, renewal and revocation.",
        flush=True,
    )


def main() -> None:
    sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "scripts/deploy/lib")]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--nginx-image", required=True, help="Local trusted image with Nginx")
    parser.add_argument("--redis-image", required=True, help="Local trusted image with Redis")
    args = parser.parse_args()
    server = os.environ.get("TEST_DATABASE_URL", "")
    database_url(server)
    if os.getuid() == 0:
        raise ValueError("Use an unprivileged local account")
    safe = {
        key: os.environ[key]
        for key in ("HOME", "PATH", "LANG", "PLAYWRIGHT_BROWSERS_PATH", "TMPDIR")
        if key in os.environ
    }
    with (
        patch.dict(os.environ, safe, clear=True),
        tempfile.TemporaryDirectory() as directory,
        ExitStack() as stack,
    ):
        temp = Path(directory).resolve()
        release, revision = unpack(args.bundle, args.sha256, temp / "release")
        print(
            f"Verified the Linux bundle for {revision}. Synthetic rehearsal only.",
            flush=True,
        )
        ensure_free(19455)
        nginx = image_id(args.nginx_image)
        redis = image_id(args.redis_image)
        subprocess.run([sys.executable, "-m", "venv", str(temp / "venv")], check=True)
        runtime = temp / "venv/bin/python"
        subprocess.run(
            [
                str(runtime),
                "-m",
                "pip",
                "--isolated",
                "install",
                "--no-cache-dir",
                "--no-compile",
                "--no-index",
                "--find-links",
                "wheels",
                "-r",
                "requirements-runtime.txt",
            ],
            cwd=release / "backend",
            stdout=subprocess.DEVNULL,
            check=True,
        )
        proxy(stack, temp, release, nginx)
        for policy in ("required", "optional"):
            trial(temp / policy, release, runtime, revision, server, policy, redis)


if __name__ == "__main__":
    os.umask(0o077)
    main()
