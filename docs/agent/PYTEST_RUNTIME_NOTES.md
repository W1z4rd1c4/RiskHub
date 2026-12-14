# Pytest Runtime Notes

Canonical runtime notes for RiskHub backend tests.

## Postgres Test Mode

- Default tests run on in-memory SQLite.
- Set `TEST_DATABASE_URL` to run the suite on Postgres.
- `tests/backend/pytest/conftest.py` applies `alembic upgrade head` once per session and truncates all tables between tests when using Postgres.
- When a live Docker stack is already using `riskhub`, point `TEST_DATABASE_URL` at a separate sibling database such as `riskhub_test`.
- Do not aim Postgres-mode pytest at the live app database; the test fixture truncates all tables between tests.
- Example:
  - `cd backend && TEST_DATABASE_URL=postgresql+asyncpg://riskhub:riskhub_dev@localhost:5432/riskhub_test pytest -v`

## Pytest Exit Hang (SQLite / aiosqlite)

- Symptom: `pytest` completes but does not exit; a non-daemon `aiosqlite` `_connection_worker_thread` remains alive.
- Canonical fix in `tests/backend/pytest/conftest.py`:
  - ensure session `event_loop` is set as current loop
  - dispose `app.state.db_engine` at session end via an autouse fixture
- Debugging:
  - set `PYTEST_THREAD_DEBUG=1` to dump remaining non-daemon threads at `pytest_sessionfinish`.

## Patching `app.state` (Starlette `State`)

- Patch `app.state` (or any Starlette `State`) through the `state_patch` fixture in
  `tests/backend/pytest/conftest.py`, never `monkeypatch.setattr`.
- Since pytest 9.2.0 (pytest-dev/pytest#10644, fixed by pytest-dev/pytest#14969)
  `monkeypatch.setattr` takes its undo value
  from the target's instance `__dict__`. `State` keeps attributes in a private mapping,
  so pytest records them as absent and deletes `app.state.redis`, `settings`, `db_engine`,
  etc. on teardown, breaking every later test that uses the module-global app.
- `state_patch` (`tests/backend/pytest/_app_state_test_support.py`) records and restores
  through the public attribute protocol; `test_app_state_patch.py` pins its semantics.
- `test_no_monkeypatch_app_state.py` enforces the rule: an AST scan of
  `tests/backend/pytest` rejects `monkeypatch.setattr`/`delattr` on a `.state` target, a
  `State()` alias or a `"....state...."` import path.

Verification date:
- 2026-03-29 (State patching: 2026-12-14)
