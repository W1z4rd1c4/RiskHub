"""Patch Starlette ``State`` (e.g. the global ``app.state``) with exact restore.

Use the ``state_patch`` fixture instead of ``monkeypatch.setattr`` for any
``State`` object. Since pytest 9.2.0 (pytest-dev/pytest#10644, fixed by
pytest-dev/pytest#14969) monkeypatch takes
its undo value from the target's instance ``__dict__``. ``State`` stores its
attributes in a private mapping behind ``__setattr__``/``__getattr__``, so
pytest records "absent" and *deletes* the attribute on teardown, leaking a
broken ``app.state`` into every later test. This helper records the value via
the public attribute protocol and restores it the same way.
"""

from __future__ import annotations

from typing import Any

_ABSENT = object()


class StatePatch:
    def __init__(self) -> None:
        self._undo: list[tuple[object, str, object]] = []

    def setattr(self, target: object, name: str, value: Any, *, raising: bool = True) -> None:
        previous = getattr(target, name, _ABSENT)
        if raising and previous is _ABSENT:
            raise AttributeError(f"{target!r} has no attribute {name!r}")
        self._undo.append((target, name, previous))
        setattr(target, name, value)

    def undo(self) -> None:
        while self._undo:
            target, name, previous = self._undo.pop()
            if previous is _ABSENT:
                if hasattr(target, name):
                    delattr(target, name)
            else:
                setattr(target, name, previous)
