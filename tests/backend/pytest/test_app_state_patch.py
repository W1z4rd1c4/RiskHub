"""The ``state_patch`` fixture must restore Starlette ``State`` exactly.

pytest 9.2's ``monkeypatch.setattr`` reads the undo value from the target's
instance ``__dict__`` (pytest-dev/pytest#10644, fixed by pytest-dev/pytest#14969).
Starlette keeps ``State``
attributes in a private mapping instead, so pytest deletes them on teardown
and the module-global ``app.state`` loses ``redis``, ``settings`` and friends
for every later test. These tests pin the restore semantics the suite needs.
"""

from __future__ import annotations

import pytest
from starlette.datastructures import State

from tests.backend.pytest._app_state_test_support import StatePatch


def test_undo_restores_existing_state_attribute_after_repeated_patches() -> None:
    state = State()
    original = object()
    state.redis = original
    patch = StatePatch()

    patch.setattr(state, "redis", "first")
    patch.setattr(state, "redis", "second")
    assert state.redis == "second"

    patch.undo()

    assert state.redis is original


def test_undo_restores_attribute_that_holds_none() -> None:
    state = State()
    state.redis = None
    patch = StatePatch()

    patch.setattr(state, "redis", "client")
    patch.undo()

    assert hasattr(state, "redis")
    assert state.redis is None


def test_undo_removes_attribute_that_was_absent_when_raising_is_disabled() -> None:
    state = State()
    patch = StatePatch()

    patch.setattr(state, "installation_id", "abc", raising=False)
    patch.undo()

    assert not hasattr(state, "installation_id")


def test_patching_missing_attribute_raises_by_default() -> None:
    patch = StatePatch()

    with pytest.raises(AttributeError, match="installation_id"):
        patch.setattr(State(), "installation_id", "abc")


def test_undo_is_idempotent() -> None:
    state = State()
    state.redis = None
    patch = StatePatch()
    patch.setattr(state, "redis", "client")

    patch.undo()
    state.redis = "later"
    patch.undo()

    assert state.redis == "later"


def test_fixture_keeps_global_app_runtime_state_across_tests_first(state_patch: StatePatch) -> None:
    from app.main import app

    state_patch.setattr(app.state, "redis", "patched-by-first-test")
    assert app.state.redis == "patched-by-first-test"


def test_fixture_keeps_global_app_runtime_state_across_tests_second(state_patch: StatePatch) -> None:
    from app.main import app

    # Runs after the test above (file order); its patch must be undone, not deleted.
    assert hasattr(app.state, "redis")
    assert app.state.redis != "patched-by-first-test"
    state_patch.setattr(app.state, "redis", "patched-by-second-test")
