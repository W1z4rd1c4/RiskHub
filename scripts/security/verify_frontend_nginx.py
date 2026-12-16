#!/usr/bin/env python3
"""Check real responses from a built frontend image without replacing its config."""

from __future__ import annotations

import argparse
import http.client
import json
import sys
import time
from html.parser import HTMLParser
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[1])
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

EXPECTED_HEADERS = {
    "x-frame-options": "DENY",
    "x-content-type-options": "nosniff",
    "referrer-policy": "strict-origin-when-cross-origin",
    "permissions-policy": "geolocation=(), microphone=(), camera=(), payment=(), usb=()",
    "strict-transport-security": "max-age=31536000; includeSubDomains; preload",
    "content-security-policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; "
        "img-src 'self'; connect-src 'self' https://login.microsoftonline.com; "
        "frame-src 'self' https://login.microsoftonline.com; frame-ancestors 'none'; "
        "form-action 'self'; base-uri 'self'; object-src 'none';"
    ),
}


def docker(*args: str) -> str:
    from riskhub_tools import process

    return process.check_output(["docker", *args], text=True, stderr=process.STDOUT).strip()


class AssetParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.assets: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        source = attributes.get("src") if tag == "script" else attributes.get("href") if tag == "link" else None
        if source and source.startswith("/") and not source.startswith("//"):
            for extension in ("js", "css"):
                if source.endswith(f".{extension}"):
                    self.assets.setdefault(extension, source)


def request(port: int, path: str, method: str = "GET", headers: dict[str, str] | None = None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request(method, path, headers=headers or {})
        response = connection.getresponse()
        body = response.read()
        response_headers: dict[str, list[str]] = {}
        for key, value in response.getheaders():
            response_headers.setdefault(key.lower(), []).append(value)
        return response.status, response_headers, body
    finally:
        connection.close()


def verify(image: str, output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    evidence: list[dict] = []
    # The production config resolves backend even though this frontend-only check
    # never proxies requests. Keep the image's config, files, and non-root user.
    container = docker("run", "-d", "--add-host", "backend:127.0.0.1", "-p", "127.0.0.1::80", image)
    try:
        (output / "image-id.txt").write_text(docker("image", "inspect", "--format", "{{.Id}}", image) + "\n")
        (output / "nginx-version.txt").write_text(docker("exec", container, "nginx", "-V") + "\n")
        (output / "nginx-config.txt").write_text(docker("exec", container, "nginx", "-T") + "\n")
        port = int(docker("port", container, "80/tcp").split(":")[-1])
        for attempt in range(30):
            try:
                if request(port, "/nginx-health")[0] == 200:
                    break
            except (OSError, http.client.HTTPException):
                pass
            time.sleep(1)
        else:
            raise AssertionError("nginx did not become ready within 30 seconds")

        def check(path: str, status: int, method: str = "GET", headers: dict[str, str] | None = None):
            actual_status, actual_headers, body = request(port, path, method, headers)
            evidence.append({"path": path, "method": method, "status": actual_status, "headers": actual_headers})
            if actual_status != status:
                raise AssertionError(f"{method} {path} returned {actual_status}, expected {status}")
            if actual_headers.get("server", []) not in ([], ["nginx"]):
                raise AssertionError(f"{path} exposed a server version or multiple Server headers")
            if len(actual_headers.get("cache-control", [])) > 1:
                raise AssertionError(f"{path} returned multiple Cache-Control fields")
            for name, value in EXPECTED_HEADERS.items():
                if actual_headers.get(name) != [value]:
                    raise AssertionError(f"{method} {path} requires exactly one valid {name} header")
            print(f"PASS {method} {path}: {status}, all security headers present exactly once", flush=True)
            return actual_headers, body

        index_headers, index = check("/", 200)
        spa_headers, spa = check("/risks/42?tab=details", 200)
        for headers in (index_headers, spa_headers):
            if headers.get("cache-control") != ["no-cache, no-store, must-revalidate"] or "expires" in headers:
                raise AssertionError("The SPA shell must use the dynamic no-store cache policy")
        if spa != index:
            raise AssertionError("SPA fallback no longer serves index.html")
        check("/login", 200)
        check("/favicon.svg", 200)
        check("/risks/42", 200, "HEAD")
        parser = AssetParser()
        parser.feed(index.decode("utf-8"))
        if set(parser.assets) != {"js", "css"}:
            raise AssertionError("Built index must reference real JS and CSS assets")
        for extension, path in parser.assets.items():
            headers, body = check(path, 200)
            if not body or body == index:
                raise AssertionError(f"{path} returned an empty asset or the SPA fallback")
            content_type = "application/javascript" if extension == "js" else "text/css"
            if headers.get("content-type") != [content_type]:
                raise AssertionError(f"{path} requires Content-Type {content_type}")
            cache_control = ", ".join(headers.get("cache-control", []))
            if "max-age=31536000" not in cache_control or "public, immutable" not in cache_control:
                raise AssertionError(f"{path} lacks the immutable asset cache policy")
            if "expires" in headers:
                raise AssertionError(f"{path} must express expiry in the single Cache-Control field")
            check(path, 200, "HEAD")
            if len(headers.get("etag", [])) != 1:
                raise AssertionError(f"{path} requires exactly one ETag")
            check(path, 304, headers={"If-None-Match": headers["etag"][0]})
        for path in ("/assets/__missing_security_probe__.js", "/assets/__missing_security_probe__.css"):
            headers, body = check(path, 404)
            if body == index:
                raise AssertionError(f"{path} returned the SPA fallback for a missing asset")
            if "immutable" in ", ".join(headers.get("cache-control", [])):
                raise AssertionError(f"{path} returned immutable caching for a 404")
        headers, body = check("/nginx-health", 200)
        if body != b"healthy\n" or headers.get("content-type") != ["text/plain"]:
            raise AssertionError("Unexpected nginx health body or content type")
        check("/nginx-health", 200, "HEAD")
        # No upstream runs in this frontend-only check. nginx must secure
        # its own gateway failures even though the API normally owns headers.
        check("/api/v1/readyz", 502)
        # A request with an unrelated authority must stop before the upstream.
        check("/api/v1/readyz", 400, headers={"Host": "untrusted.invalid"})
        check("/.git/config", 403)
    finally:
        (output / "responses.json").write_text(json.dumps(evidence, indent=2) + "\n")
        try:
            (output / "container.log").write_text(docker("logs", container) + "\n")
        finally:
            docker("rm", "-f", container)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True, help="already-built production frontend image")
    parser.add_argument("--output", type=Path, default=Path("tests/results/frontend/nginx-security"))
    args = parser.parse_args()
    verify(args.image, args.output)


if __name__ == "__main__":
    main()
