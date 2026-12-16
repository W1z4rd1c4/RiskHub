"""Disposable native Docker installation and HTTPS edge for the operator audit."""

from __future__ import annotations

import argparse
import base64
import json
import os
import secrets
import ssl
import stat
import uuid
from http.cookies import SimpleCookie
from pathlib import Path

from riskhub_tools import process

from prod_readiness_audit.native_evidence import native_proxy_receipt


def _replace_scaffold(path: Path, value: str) -> None:
    """Replace a placeholder without changing the owner or relaxing its mode."""
    previous = path.stat(follow_symlinks=False)
    mode = 0o400 if path.name.startswith("local_") else 0o440
    if not stat.S_ISREG(previous.st_mode) or stat.S_IMODE(previous.st_mode) != mode:
        raise ValueError(f"Unsafe audit scaffold for {path.name}")
    replacement = path.with_suffix(".new")
    with os.fdopen(os.open(replacement, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o400), "w") as stream:
        stream.write(value + "\n")
        os.fchown(stream.fileno(), previous.st_uid, previous.st_gid)
        os.fchmod(stream.fileno(), mode)
    replacement.replace(path)


def configure(root: Path, *, postgres_port: int, frontend_port: int, tls_port: int) -> None:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    config = root / "riskhub.env"
    template = config.read_text(encoding="utf-8").splitlines()
    if not {"AUTH_MODE=password", "DIRECTORY_PROVIDER=none", "LOCAL_MFA_POLICY=required"}.issubset(template):
        raise ValueError("Expected the native required-MFA template from deploy.sh init")
    # Keep the actual native template, including the selected policy, and the
    # generated keyring. Populate only the audit-specific fields and placeholders.
    replacements = {
        "PUBLIC_URL": f"https://127.0.0.1:{tls_port}",
        "FRONTEND_BIND_PORT": str(frontend_port),
        "LOCAL_SMTP_HOST": "127.0.0.1",
    }
    config.write_text(
        "".join(
            f"{name}={replacements[name]}\n" if (name := line.partition("=")[0]) in replacements else line + "\n"
            for line in template
        ),
        encoding="utf-8",
    )
    approvers = [
        {
            "id": f"audit-{number}",
            "name": f"Audit approver {number}",
            "public_key": base64.b64encode(Ed25519PrivateKey.generate().public_key().public_bytes_raw()).decode(),
        }
        for number in (1, 2)
    ]
    for name, value in {
        "database_url": f"postgresql+asyncpg://riskhub:riskhub_audit@host.docker.internal:{postgres_port}/riskhub_native",
        "secret_key": secrets.token_urlsafe(48),
        "redis_password": secrets.token_urlsafe(32),
        "local_smtp_password": secrets.token_urlsafe(32),
        "local_recovery_approvers": json.dumps({"version": 1, "approvers": approvers}),
    }.items():
        _replace_scaffold(root / "secrets" / name, value)


def start_edge(root: Path, *, frontend_port: int, tls_port: int) -> None:
    """Run the documented upstream TLS hop on loopback in front of the shipped nginx."""
    key, cert = root / "edge.key", root / "edge.crt"
    process.run(
        [
            "openssl",
            "req",
            "-new",
            "-x509",
            "-nodes",
            "-days",
            "1",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:prime256v1",
            "-subj",
            "/CN=127.0.0.1",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
    )
    key.chmod(0o400)
    nginx = root / "edge.conf"
    nginx.write_text(
        f"""
pid /tmp/riskhub-edge.pid;
error_log stderr;
events {{}}
http {{
    access_log off;
    server_tokens off;
    server {{
        listen 127.0.0.1:{tls_port} ssl;
        ssl_certificate "{cert}";
        ssl_certificate_key "{key}";
        location / {{
            proxy_pass http://127.0.0.1:{frontend_port};
            proxy_set_header Host $host;
            proxy_set_header X-Forwarded-For $remote_addr;
            proxy_set_header X-Forwarded-Proto $scheme;
        }}
    }}
}}
""",
        encoding="utf-8",
    )
    process.run(["nginx", "-c", str(nginx)], check=True)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _check_services(root: Path, *, backend: str, frontend: str, redis: str) -> None:
    # The two releases may resolve to identical digests. Even in that case, an
    # upgrade or rollback must actually replace all three application containers.
    services = {
        "riskhub-backend": backend,
        "riskhub-backend-scheduler": backend,
        "riskhub-frontend": frontend,
        # The upgrade build carries an audit-only label to change this digest.
        "riskhub-redis": redis,
    }
    previous_file = root / "service-ids.json"
    previous = json.loads(previous_file.read_text()) if previous_file.exists() else {}
    current = {}
    for service, image in services.items():
        result = process.run(
            ["docker", "container", "inspect", "--format", "{{.Id}} {{.State.Running}} {{.Config.Image}}", service],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        container_id, running, actual = result.stdout.split()
        _require(running == "true" and actual == image, f"Expected candidate image for {service}")
        _require(container_id != previous.get(service), f"Expected replacement of {service}")
        current[service] = container_id
    previous_file.write_text(json.dumps(current), encoding="utf-8")


def _check_redis_state(root: Path, stage: str) -> None:
    # The only value this control writes has a unique key and expires even if
    # a failed upgrade prevents the final GETDEL.
    marker = root / "redis-probe"
    if stage == "deploy":
        key = f"riskhub:audit:{uuid.uuid4()}"
        marker.write_text(key, encoding="utf-8")
        command = ["SET", key, "retained", "EX", "14400", "NX"]
    else:
        command = ["GETDEL" if stage == "rollback" else "GET", marker.read_text()]
    script = r"""
REDISCLI_AUTH="$(tr -d '\r\n' < "$RISKHUB_REDIS_PASSWORD_FILE")"
export REDISCLI_AUTH
exec redis-cli --raw "$@"
"""
    result = process.run(
        ["docker", "exec", "riskhub-redis", "sh", "-ec", script, "sh", *command],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    expected = "OK" if stage == "deploy" else "retained"
    # redis-cli can print an authentication error to stderr and still return
    # a successful reply when the server does not require authentication.
    _require(not result.stderr and result.stdout.strip() == expected, f"Redis continuity check failed after {stage}")


def _check_proxy_log(request_id: str) -> None:
    # Never echo application logs into the audit. Correlate a fresh request with
    # the effective client that was resolved by the running API behind both hops.
    logs = process.run(
        ["docker", "logs", "--tail", "300", "riskhub-backend"],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    for line in (logs.stdout + "\n" + logs.stderr).splitlines():
        if request_id not in line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if (
            isinstance(event, dict)
            and event.get("request_id") == request_id
            and event.get("event") == "request_completed"
            and event.get("path") == "/api/v1/auth/config"
            and event.get("method") == "GET"
            and event.get("status_code") == 200
            and event.get("client_ip") == "127.0.0.2"
        ):
            return
    raise RuntimeError("The native API did not resolve the actual TLS client through the trusted proxy")


def check_proxy(root: Path, *, tls_port: int) -> None:
    import httpx

    context = ssl.create_default_context(cafile=str(root / "edge.crt"))
    origin = f"https://127.0.0.1:{tls_port}"
    request_id = str(uuid.uuid4())

    def request(method: str, action: str, expected: int, headers: dict[str, str]) -> httpx.Response:
        # Preserve the source address checked in the API log. Each probe needs
        # an empty cookie jar, including the deliberate missing-CSRF request.
        transport = httpx.HTTPTransport(verify=context, trust_env=False, local_address="127.0.0.2")
        with httpx.Client(transport=transport, trust_env=False, follow_redirects=False, timeout=15) as client:
            response = client.request(method, f"{origin}/api/v1/auth/{action}", headers=headers)
        _require(
            response.status_code == expected,
            f"Native HTTPS {action} returned {response.status_code}, expected {expected}",
        )
        return response

    config = request("GET", "config", 200, {"X-Request-ID": request_id, "X-Forwarded-For": "192.0.2.1"}).json()
    _require(
        config["auth_mode"] == "password"
        and config["identity"]["mode"] == "native"
        and config["identity"]["external_directory"] == "disabled"
        and config["local_mfa_policy"] == "required"
        and config["password_login_enabled"] is True
        and config["demo_login_enabled"] is False
        and config["sso"]["enabled"] is False,
        "Expected native auth through the production proxy",
    )
    _check_proxy_log(request_id)
    request("GET", "config", 400, {"Host": "invalid.example.com"})
    response = request("GET", "csrf", 204, {})
    cookie = SimpleCookie()
    for header in response.headers.get_list("set-cookie"):
        cookie.load(header)
    token = cookie["riskhub_csrf_token"]
    _require(bool(token.value and token["secure"] and token["httponly"]), "Expected a Secure HttpOnly CSRF cookie")
    _require(response.headers.get_list("x-csrf-token") == [token.value], "Expected one matching CSRF header")
    headers = {"Cookie": f"{token.key}={token.value}", "X-CSRF-Token": response.headers["x-csrf-token"]}
    request("POST", "refresh", 403, {**headers, "Origin": "https://invalid.example.com"})
    request("POST", "refresh", 403, {"Origin": origin})
    request("POST", "refresh", 401, {**headers, "Origin": origin})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    config, edge, probe = (actions.add_parser(name) for name in ("configure", "edge", "probe"))
    for action in (config, edge, probe):
        action.add_argument("--tls-port", type=int, required=True)
    for action in (config, edge):
        action.add_argument("--frontend-port", type=int, required=True)
    config.add_argument("--postgres-port", type=int, required=True)
    probe.add_argument("--stage", choices=("deploy", "upgrade", "rollback"), required=True)
    probe.add_argument("--backend-image", required=True)
    probe.add_argument("--redis-image", required=True)
    probe.add_argument("--frontend-image", required=True)
    args = parser.parse_args()
    root = Path(os.environ["RISKHUB_RUNTIME_DIR"]).parent
    if args.action == "configure":
        configure(
            root,
            postgres_port=args.postgres_port,
            frontend_port=args.frontend_port,
            tls_port=args.tls_port,
        )
    elif args.action == "edge":
        start_edge(root, frontend_port=args.frontend_port, tls_port=args.tls_port)
    else:
        _check_services(root, backend=args.backend_image, frontend=args.frontend_image, redis=args.redis_image)
        _check_redis_state(root, args.stage)
        check_proxy(root, tls_port=args.tls_port)
        print(native_proxy_receipt(args.stage))


if __name__ == "__main__":
    main()
