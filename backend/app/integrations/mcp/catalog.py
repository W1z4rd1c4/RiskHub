"""Explicit, reviewed operation identities. A new web route grants no agent access."""

import csv
from dataclasses import dataclass
from functools import cache
from pathlib import Path

MODES = frozenset({"read", "change", "export", "handoff", "internal"})


@dataclass(frozen=True, slots=True)
class Operation:
    module: str
    action: str
    method: str
    path: str
    mode: str
    ticket: str

    @property
    def key(self) -> str:
        return f"{self.module}.{self.action}"


@cache
def operations() -> tuple[Operation, ...]:
    with Path(__file__).with_name("operations.csv").open("r", encoding="utf-8") as stream:
        return tuple(Operation(**row) for row in csv.DictReader(stream))
