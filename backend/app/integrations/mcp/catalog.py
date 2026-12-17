"""Explicit, reviewed operation identities. A new web route grants no agent access."""

import csv
from dataclasses import dataclass
from importlib.resources import files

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


def operations() -> tuple[Operation, ...]:
    with files(__package__).joinpath("operations.csv").open("r", encoding="utf-8") as stream:
        return tuple(Operation(**row) for row in csv.DictReader(stream))
