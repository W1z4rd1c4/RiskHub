"""Produce a private RiskHub plugin archive from a protected installation registration."""

from __future__ import annotations

import argparse
import io
import json
import os
import zipfile
from pathlib import Path

from app.integrations.mcp.qualification import PLUGIN_VERSION
from app.integrations.mcp.registration import SCOPES, Registration, read_registration


def _manifest(*, rehearsal: bool, compatibility: bool) -> tuple[str, dict]:
    identity = {
        "name": "riskhub-rehearsal" if rehearsal else "riskhub",
        "version": PLUGIN_VERSION,
        "description": (
            "Isolated synthetic RiskHub rehearsal only."
            if rehearsal
            else "Work with RiskHub records under your own access and approval rules."
        ),
    }
    interface = {
        "displayName": "RiskHub rehearsal" if rehearsal else "RiskHub",
        "shortDescription": "Test with synthetic data" if rehearsal else "Review and update RiskHub",
        "category": "Productivity",
    }
    if compatibility:
        # Some Codex loaders stop at a 1.1 root manifest even with a fallback.
        # Ship just one entry point, using the exact same connection and skill.
        return ".codex-plugin/plugin.json", {
            **identity,
            "interface": interface,
            "skills": "./skills/",
            "mcpServers": "./mcp.json",
        }
    return "plugin.json", {
        "$schema": "https://agent-plugins.org/schemas/1.1.0/plugin.schema.json",
        **identity,
        "extensions": {"com.openai": {"interface": interface}},
    }


def connection(registration: Registration) -> dict:
    public = registration.issuer
    auth = {
        "type": "oauth",
        "authorizationUrl": public + "/api/oauth/authorize",
        "tokenUrl": public + "/api/oauth/token",
        "client": {
            "mode": "provided",
            "clientId": registration.client_id,
            "tokenEndpointAuthMethod": "client_secret_basic",
        },
        "baseScopes": list(SCOPES),
        "defaultScopes": list(SCOPES),
    }
    return {
        "$schema": "https://agent-plugins.org/schemas/1.1.0/mcp.schema.json",
        "mcpServers": {
            "riskhub": {
                "type": "streamable-http",
                "url": registration.resource,
                "extensions": {"com.openai": {"auth": auth}},
            }
        },
    }


def package(
    registration: Registration,
    *,
    public_key: str | None = None,
    rehearsal: bool = False,
    rehearsal_id: str | None = None,
    codex: bool = False,
) -> bytes:
    if (
        rehearsal != registration.rehearsal
        or not registration.qualified(public_key, rehearsal_id)
        or (not rehearsal and not registration.verified())
    ):
        raise ValueError("Both clients and the installed build require verification")
    path, manifest = _manifest(
        rehearsal=rehearsal, compatibility=codex and registration.codex_package == "compatibility"
    )
    entries = {
        path: json.dumps(manifest, indent=2),
        "mcp.json": json.dumps(connection(registration), indent=2),
        "skills/riskhub/SKILL.md": Path(__file__).with_name("assistant.md").read_text(encoding="utf-8"),
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, value in entries.items():
            archive.writestr(zipfile.ZipInfo(name), value.encode("utf-8"))
    return out.getvalue()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema", action="store_true", help="Print the operator registration JSON schema")
    parser.add_argument("--registration", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--codex", action="store_true", help="Use the Codex format in the signed registration")
    parser.add_argument(
        "--rehearsal", action="store_true", help="Private test package for a separate synthetic installation"
    )
    args = parser.parse_args()
    if args.schema:
        if args.rehearsal or args.output or args.registration or args.codex:
            parser.error("Use --schema on its own")
        print(json.dumps(Registration.model_json_schema(), indent=2))
        return
    if not args.registration or not args.output or args.output.suffix != ".zip":
        parser.error("Provide --registration and an unused --output ZIP file")
    try:
        payload = package(
            read_registration(str(args.registration)),
            public_key=os.environ.get("MCP_RELEASE_PUBLIC_KEY"),
            rehearsal=args.rehearsal,
            codex=args.codex,
            rehearsal_id=os.environ.get("MCP_REHEARSAL_INSTALLATION_ID"),
        )
        with os.fdopen(os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as target:
            target.write(payload)
    except (ValueError, OSError):
        parser.error("Check private registration, verification status, permissions and unused ZIP path")


if __name__ == "__main__":
    main()
