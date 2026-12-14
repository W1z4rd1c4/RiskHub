"""JSON evidence parsing that refuses repeated object keys.

``json.loads`` keeps the last value of a repeated key, so ``{"status": "FAIL",
"status": "PASS"}`` would read as PASS. Release evidence (the decision gate's
``decision.json``/``findings.json`` and the negative-network results) is parsed
here instead. Standard library only.
"""

from __future__ import annotations

import json


class DuplicateKeyError(ValueError):
    """A JSON object repeats ``key``."""

    def __init__(self, key: str) -> None:
        super().__init__(f"repeats key {key!r}")
        self.key = key


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateKeyError(key)
        result[key] = value
    return result


def loads_unique(text: str) -> object:
    """``json.loads`` that raises ``DuplicateKeyError`` for any repeated object key."""
    return json.loads(text, object_pairs_hook=_unique_object)
