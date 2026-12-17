"""Offline release decisions for this build. No client or chat message can qualify it."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Annotated, Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import BaseModel, ConfigDict, Field

from app.core.datetime_utils import utc_now

PLUGIN_VERSION = "0.1.0"
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Revision = Annotated[str, Field(pattern=r"^[a-f0-9]{40}$")]
Version = Annotated[str, Field(pattern=r"^[A-Za-z0-9._-]{1,128}$")]


def installed_revision() -> str:
    """A missing build marker withholds only the integration."""
    try:
        version = Path(__file__).with_name("candidate.txt").read_text(encoding="ascii").strip()
        if re.fullmatch(r"[a-f0-9]{40}", version) and version != "0" * 40:
            return version
    except (OSError, UnicodeError):
        pass
    return ""


def fingerprint(data: dict) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    purpose: Literal["release", "rehearsal"]
    plugin: Literal["riskhub"]
    version: Version
    revision: Revision
    chatgpt: Version
    codex: Version
    evidence: Digest
    issued: int = Field(gt=0)
    expires: int = Field(ge=0)
    registration: Digest

    def payload(self) -> bytes:
        return b"riskhub-private-plugin-v1\x00" + bytes.fromhex(fingerprint(self.model_dump()))


class Qualification(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    decision: Decision
    signature: str = Field(pattern=r"^[a-f0-9]{128}$", repr=False)

    def valid(
        self,
        *,
        public_key: str | None,
        interaction_key: str,
        clients: tuple[str, str],
        registration: str,
        rehearsal_allowed: bool,
    ) -> bool:
        decision = self.decision
        now = int(utc_now().timestamp())
        if (
            not public_key
            or not re.fullmatch(r"[a-f0-9]{64}", public_key)
            or public_key in {interaction_key, "0" * 64}
            or decision.registration != registration
            or decision.version != PLUGIN_VERSION
            or decision.revision != installed_revision()
            or (decision.chatgpt, decision.codex) != clients
            or decision.issued > now
            or decision.evidence == "0" * 64
        ):
            return False
        try:
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key)).verify(
                bytes.fromhex(self.signature), decision.payload()
            )
        except (ValueError, InvalidSignature):
            return False
        if decision.purpose == "release":
            return not decision.expires and not rehearsal_allowed
        return rehearsal_allowed and now < decision.expires <= decision.issued + 86400
