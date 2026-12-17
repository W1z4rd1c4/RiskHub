"""Ephemeral test registration and synthetic operator evidence, never live verification."""

from __future__ import annotations

import hashlib
import json
import secrets
from uuid import uuid4

import pytest_asyncio
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.core.config import Settings
from app.integrations.mcp.registration import Evidence, Registration
from app.models import InstallationIdentity
from app.models.plugin import PluginPolicy


class Deployment:
    def __init__(self, path, identity):
        self.private_key = Ed25519PrivateKey.generate()
        self.secret = secrets.token_urlsafe(48)
        self.file = path
        self.identity = identity
        self.settings = Settings(debug=True, mock_auth_enabled=True).model_copy(
            update={
                "auth_mode": identity.auth_mode,
                "mock_auth_enabled": False,
                "public_url": "https://web.example.test",
                "mcp_registration_file": str(path),
            }
        )
        checks = dict.fromkeys(Evidence.model_fields, "verified")
        self.data = {
            "schema_version": 1,
            "installation_id": identity.installation_id,
            "workspace": "Synthetic",
            "issuer": self.settings.public_url,
            "resource": "https://tunnel.example.test/mcp",
            "callback": "https://client.example.test/oauth/callback",
            "client_id": "test-client",
            "client_secret_sha256": hashlib.sha256(self.secret.encode()).hexdigest(),
            "interaction_key": self.private_key.public_key().public_bytes_raw().hex(),
            "chatgpt": dict(checks, version="test", reference="fixture-a"),
            "codex": dict(checks, version="test", reference="fixture-b"),
        }
        self.save()

    def save(self):
        self.file.write_text(json.dumps(self.data), encoding="utf-8")

    @property
    def registration(self):
        return Registration.model_validate_json(self.file.read_bytes())

    async def approve(self, db):
        policy = PluginPolicy(approved_registration=self.registration.fingerprint())
        db.add(policy)
        await db.commit()
        return policy


@pytest_asyncio.fixture
async def deployment(tmp_path, db_session):
    identity = InstallationIdentity(
        id=1, installation_id=str(uuid4()), auth_mode="password", establishment_source="test"
    )
    db_session.add(identity)
    await db_session.commit()
    return Deployment(tmp_path / "synthetic.json", identity)
