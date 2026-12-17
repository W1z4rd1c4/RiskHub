"""Produce a private RiskHub plugin archive from a protected installation registration."""

from __future__ import annotations

import argparse
import io
import json
import zipfile
from importlib.resources import files
from pathlib import Path

from app.integrations import mcp
from app.integrations.mcp.registration import PLUGIN_VERSION, SCOPES, Registration, read_registration

MANIFEST = {
    "$schema": "https://agent-plugins.org/schemas/1.1.0/plugin.schema.json",
    "name": "riskhub",
    "version": PLUGIN_VERSION,
    "description": "Work with RiskHub records under your own access and approval rules.",
    "extensions": {
        "com.openai": {
            "interface": {
                "displayName": "RiskHub",
                "shortDescription": "Review and update RiskHub",
                "category": "Productivity",
            }
        }
    },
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


def package(registration: Registration, *, rehearsal: bool = False) -> bytes:
    if not rehearsal and not registration.verified():
        raise ValueError("Both clients require verification")
    manifest = dict(MANIFEST)
    if rehearsal:
        manifest.update(name="riskhub-rehearsal", description="Isolated synthetic RiskHub rehearsal only.")
        manifest["extensions"] = {
            "com.openai": {
                "interface": {
                    "displayName": "RiskHub rehearsal",
                    "shortDescription": "Test with synthetic data",
                    "category": "Productivity",
                }
            },
        }
    entries = {
        "plugin.json": json.dumps(manifest, indent=2),
        "mcp.json": json.dumps(connection(registration), indent=2),
        "skills/riskhub/SKILL.md": files(mcp).joinpath("assistant.md").read_text(encoding="utf-8"),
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
    parser.add_argument(
        "--rehearsal", action="store_true", help="Private test package for a separate synthetic installation"
    )
    args = parser.parse_args()
    if args.schema:
        print(json.dumps(Registration.model_json_schema(), indent=2))
        return
    if not args.registration or not args.output or args.output.suffix != ".zip":
        parser.error("Provide --registration and an unused --output ZIP file")
    try:
        payload = package(read_registration(str(args.registration)), rehearsal=args.rehearsal)
    except (ValueError, OSError):
        parser.error("Check private registration format, permissions and verification status")
    with args.output.open("xb") as target:
        target.write(payload)


if __name__ == "__main__":
    main()
