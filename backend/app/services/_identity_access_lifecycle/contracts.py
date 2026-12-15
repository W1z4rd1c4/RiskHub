from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.models import User
from app.schemas.directory import DirectoryImportResponse


@dataclass(frozen=True)
class IdentityImportOutcome:
    status: Literal["created", "updated", "conflict", "skipped", "directory_disabled"]
    user: User | None
    response: DirectoryImportResponse | None = None
    reason: str | None = None
