"""Private operator-owned registration. Invalid input can only disable the integration."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.config import Settings
from app.models import InstallationIdentity

from .qualification import Qualification, fingerprint

Check = Literal["pending", "verified", "failed", "transient"]
Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9._-]{1,128}$")]
Surface = Literal["chatgpt", "codex"]
SCOPES = ("riskhub.read", "riskhub.change", "offline_access")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Evidence(Strict):
    """Results recorded by the operator for this exact private client installation."""

    transport: Check
    discovery: Check
    sign_in: Check
    callback: Check
    token: Check
    account: Check
    workspace: Check
    interaction: Check
    presentation: Check
    review: Check
    version: Identifier
    reference: Identifier

    def checks(self) -> dict[str, str]:
        return self.model_dump(exclude={"version", "reference"})


def https_url(value: str, *, origin: bool = False) -> str:
    parsed = urlsplit(value)
    if (
        not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?(?:/[A-Za-z0-9._~/-]*)?", value)
        or not parsed.hostname
        or parsed.port == 0
        or parsed.hostname.endswith(".")
        or (origin and parsed.path)
        or set(parsed.path.split("/")) & {".", ".."}
        or "//" in parsed.path
    ):
        raise ValueError("An exact HTTPS location is required")
    return value


class Registration(Strict):
    schema_version: Literal[1]
    installation_id: UUID
    workspace: Identifier
    issuer: str
    resource: str
    client_id: Identifier
    callback: str
    client_secret_sha256: str = Field(pattern=r"^[a-f0-9]{64}$", repr=False)
    interaction_key: str = Field(pattern=r"^[a-f0-9]{64}$", repr=False)
    chatgpt: Evidence
    codex: Evidence
    # Include the actual Codex loader in the operator fingerprint and approval.
    codex_package: Literal["portable", "compatibility"] = "portable"
    qualification: Qualification | None = Field(default=None, repr=False)

    @field_validator("issuer")
    @classmethod
    def validate_issuer(cls, value: str) -> str:
        return https_url(value, origin=True)

    @field_validator("resource", "callback")
    @classmethod
    def validate_url(cls, value: str) -> str:
        return https_url(value)

    @model_validator(mode="after")
    def validate_binding(self) -> Registration:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(self.interaction_key))
        if (
            self.resource in {self.callback, self.issuer}
            or self.callback == self.issuer
            or self.interaction_key == "0" * 64
            or self.client_secret_sha256 == "0" * 64
            or self.chatgpt.reference == self.codex.reference
        ):
            raise ValueError("Invalid registration")
        return self

    def fingerprint(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()

    def operator_fingerprint(self) -> str:
        return fingerprint(self.model_dump(mode="json", exclude={"qualification"}))

    @property
    def rehearsal(self) -> bool:
        return bool(self.qualification and self.qualification.decision.purpose == "rehearsal")

    def qualified(self, public_key: str | None, rehearsal_id: str | None = None) -> bool:
        if not self.qualification or (rehearsal_id and rehearsal_id != str(self.installation_id)):
            return False
        return self.qualification.valid(
            public_key=public_key,
            interaction_key=self.interaction_key,
            clients=(self.chatgpt.version, self.codex.version),
            registration=self.operator_fingerprint(),
            rehearsal_allowed=bool(rehearsal_id),
        )

    def checks(self) -> dict[str, dict[str, str]]:
        return {"chatgpt": self.chatgpt.checks(), "codex": self.codex.checks()}

    def verified(self) -> bool:
        return all(check == "verified" for checks in self.checks().values() for check in checks.values())


def read_registration(filename: str) -> Registration:
    path = Path(filename)
    if not path.is_file():
        raise ValueError("Expected a registration file")
    with path.open("rb") as stream:
        raw = stream.read(16385)
    if len(raw) > 16384:
        raise ValueError("Registration too large")
    return Registration.model_validate_json(raw)


def assess(settings: Settings, identity: InstallationIdentity | None) -> tuple[Registration | None, str]:
    if not settings.mcp_registration_file:
        return None, "missing"
    try:
        config = read_registration(settings.mcp_registration_file)
    except (OSError, ValueError):
        return None, "invalid"
    if (
        not identity
        or settings.mock_auth_enabled
        or identity.auth_mode != settings.auth_mode
        or str(config.installation_id) != identity.installation_id
        or (settings.auth_mode == "password" and config.issuer != (settings.public_url or "").rstrip("/"))
        or (
            settings.auth_mode == "microsoft_sso"
            and (
                config.issuer not in settings.cors_origins
                or not identity.tenant_id
                or identity.tenant_id != settings.entra_tenant_id
            )
        )
    ):
        return None, "identity"
    if not config.verified():
        if not config.rehearsal or any(
            check not in {"pending", "verified"} for checks in config.checks().values() for check in checks.values()
        ):
            return config, "verification"
    if not config.qualified(settings.mcp_release_public_key, settings.mcp_rehearsal_installation_id):
        return config, "qualification"
    return config, "verified"
