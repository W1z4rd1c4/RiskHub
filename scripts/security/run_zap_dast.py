#!/usr/bin/env python3
"""Check the shipped nginx and API over local HTTPS with OWASP ZAP."""

from __future__ import annotations

import json
import os
import re
import secrets
import ssl
import sys
import tempfile
from http.client import HTTPMessage
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.request import HTTPSHandler, OpenerDirector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from riskhub_tools import process
from security.verify_frontend_nginx import EXPECTED_HEADERS

SCRIPTS = Path(__file__).resolve().parents[1]
FIXTURES = SCRIPTS / "security/zap"
OUTPUT = SCRIPTS.parent / "tests/results/security/zap-dast.json"
CSRF_PATH = "/api/v1/auth/csrf"
# The API is more restrictive than the SPA. A proxy replacing the middleware's
# policy with its fallback would still emit a single CSP, but weaken it.
API_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; "
    "img-src 'self'; connect-src 'self'; frame-ancestors 'none'; form-action 'self'; "
    "base-uri 'self'; object-src 'none'; upgrade-insecure-requests"
)
ROUTES = {
    "/": 200,
    "/login": 200,
    CSRF_PATH: 204,
    "/api/v1/auth/me": 401,
    "/api/v1/readyz": 200,
    "/favicon.svg": 200,
    "/nginx-health": 200,
    "/api/v1/auth/connections": 401,
    "/api/v1/admin/ai-integration": 401,
    "/api/oauth/authorize": 400,
    "/api/oauth/token": 405,
    "/.well-known/oauth-authorization-server": 404,
    "/.well-known/oauth-protected-resource": 404,
    "/.well-known/oauth-protected-resource/mcp": 404,
    "/mcp": 404,
}
LEVELS = ("Informational", "Low", "Medium", "High")


def check_headers(path: str, headers: HTTPMessage) -> list[str]:
    """Keep repeated fields separate. A dict would silently discard duplicates."""
    errors = []
    expected = dict(EXPECTED_HEADERS)
    if path.startswith(("/api/", "/.well-known/oauth-")):
        expected["content-security-policy"] = API_CSP
        expected["cross-origin-resource-policy"] = "same-origin"
    if path.startswith(("/api/v1/auth/", "/api/v1/admin/ai-integration", "/api/oauth/", "/.well-known/oauth-")):
        expected.update({"referrer-policy": "no-referrer", "cache-control": "no-store"})
    elif path == "/favicon.svg":
        expected["cache-control"] = "public, immutable, max-age=31536000"
    else:
        expected["cache-control"] = "no-cache, no-store, must-revalidate"
    for key, value in expected.items():
        if headers.get_all(key) != [value]:
            errors.append(f"expected exactly one valid {key}")

    if headers.get_all("server", []) not in ([], ["nginx"]):
        errors.append("unexpected Server disclosure")
    if path == CSRF_PATH:
        cookies = SimpleCookie()
        fields = headers.get_all("set-cookie", [])
        for field in fields:
            cookies.load(field)
        token = cookies.get("riskhub_csrf_token")
        if not (
            len(fields) == 1
            and token
            and token.value
            and token["secure"]
            and token["httponly"]
            and token["samesite"].lower() in {"lax", "strict"}
            and headers.get_all("x-csrf-token") == [token.value]
        ):
            errors.append("expected a Secure HttpOnly SameSite cookie and matching CSRF response header")
    elif "x-csrf-token" in headers:
        errors.append("unexpected CSRF value outside the seed endpoint")
    if path != CSRF_PATH and ("set-cookie" in headers or "location" in headers):
        errors.append("unexpected cookie or redirect from anonymous check")
    return errors


def check_responses(port: int, cert: Path) -> dict:
    # Trust only the ephemeral certificate and contact loopback directly.
    # An HTTPS-only opener preserves 401 and redirect responses as received.
    context = ssl.create_default_context(cafile=str(cert))
    opener = OpenerDirector()
    opener.add_handler(HTTPSHandler(context=context))
    results = {}
    for path, expected in ROUTES.items():
        with opener.open(f"https://127.0.0.1:{port}{path}", timeout=10) as response:
            errors = check_headers(path, response.headers)
            results[path] = {"status": response.status, "expected": expected, "errors": errors}
    return results


def summarize(report: dict, origin: str, responses: dict) -> dict:
    """Keep only counts, known paths and rule identifiers, never raw evidence."""
    (site,) = report["site"]
    totals = [
        item["statistic"]
        for item in report["insights"]
        if item["site"] == origin and item["key"] == "insight.endpoint.total"
    ]
    if site["@name"] != origin or totals != [str(len(ROUTES))] or responses.keys() != ROUTES.keys():
        raise ValueError("Missing or unexpected ZAP target or endpoint coverage")
    counts = dict.fromkeys(LEVELS, 0)
    findings = []
    known_urls = {origin + path: path for path in ROUTES}
    for alert in site["alerts"]:
        rule = alert["alertRef"]
        risk = str(alert["riskcode"])
        if not re.fullmatch(r"[0-9]+(?:-[0-9]+)?", rule) or risk not in {"0", "1", "2", "3"}:
            raise ValueError("Invalid ZAP rule or risk code")
        urls = {instance["uri"] for instance in alert["instances"]}
        if not urls or not urls.issubset(known_urls):
            raise ValueError("Missing or out-of-scope ZAP alert instances")
        paths = {known_urls[url] for url in urls}
        level = LEVELS[int(risk)]
        counts[level] += 1
        findings.append({"rule": rule, "level": level, "instances": int(alert["count"]), "paths": sorted(paths)})
    failed = (
        counts["High"]
        or counts["Medium"]
        or any(responses[path]["errors"] or responses[path]["status"] != expected for path, expected in ROUTES.items())
    )
    return {
        "result": "FAIL" if failed else "PASS",
        "zap_version": report["@version"],
        "responses": responses,
        "counts": counts,
        "alerts": findings,
    }


def scan(work: Path, port: int) -> dict:
    responses = check_responses(port, work / "tls/edge.crt")
    profile = work / "profile"
    profile.mkdir()
    zap = process.run(
        [
            "zap.sh",
            "-cmd",
            "-silent",
            "-host",
            "127.0.0.1",
            "-port",
            "0",
            "-dir",
            profile,
            "-autorun",
            FIXTURES / "plan.yaml",
        ],
        env={**os.environ, "RISKHUB_DAST_PORT": str(port), "RISKHUB_DAST_REPORT": str(work)},
        timeout=300,
    )
    if zap.returncode:
        return {"result": "FAIL", "responses": responses, "scanner_exit": zap.returncode}
    report = json.loads((work / "raw.json").read_text(encoding="utf-8"))
    return summarize(report, f"https://127.0.0.1:{port}", responses)


def check_stack(work: Path) -> dict:
    tls = work / "tls"
    tls.mkdir()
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
            tls / "edge.key",
            "-out",
            tls / "edge.crt",
        ],
        check=True,
    )
    # Only this subdirectory is mounted read-only into the unprivileged
    # nginx container. The enclosing temporary directory is owner-only.
    tls.chmod(0o755)
    for path in tls.iterdir():
        path.chmod(0o444)
    env = {**os.environ, "DAST_TLS_DIR": str(tls)}
    for key in ("DAST_KEY", "DAST_ENTRA", "DAST_DB", "DAST_REDIS"):
        env[key] = secrets.token_hex(40)
    compose = [
        "docker",
        "compose",
        "--env-file",
        os.devnull,
        "-p",
        f"riskhub-zap-{secrets.token_hex(6)}",
        "-f",
        FIXTURES / "compose.yaml",
    ]
    try:
        process.run([*compose, "up", "--wait", "--wait-timeout", "180"], env=env, check=True)
        address = process.run(
            [*compose, "port", "frontend", "8443"], env=env, text=True, stdout=process.PIPE, check=True
        ).stdout.strip()
        match = re.fullmatch(r"127\.0\.0\.1:(\d+)", address)
        if not match:
            raise ValueError("Expected a loopback-only HTTPS listener")
        return scan(work, int(match[1]))
    finally:
        process.run([*compose, "down", "--volumes"], env=env, check=True)


def main() -> int:
    summary = {"result": "FAIL", "error": "DAST did not complete. Check the job log."}
    try:
        with tempfile.TemporaryDirectory(prefix="riskhub-zap-") as directory:
            summary = check_stack(Path(directory))
    finally:
        data = json.dumps(summary, indent=2)
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT.write_text(data + "\n", encoding="utf-8")
        print(data)
    return 0 if summary["result"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
