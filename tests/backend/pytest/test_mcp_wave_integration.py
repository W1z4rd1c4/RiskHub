"""Regression tests for MCP x Wave 4A/5B lock ordering, rotation publication, and deferred cache invalidation."""

from __future__ import annotations

import inspect
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.orphaned_items import ORPHAN_OVERVIEW_CACHE
from app.api.v1.endpoints.users.summary import SHELL_SUMMARY_CACHE
from app.models import (
    ActivityLog,
    AssetAssetLink,
    Department,
    GlobalConfig,
    Notification,
    NotificationType,
    OrphanedItem,
    PluginReceipt,
    User,
)
from app.schemas.orphaned_item import OrphanedItemsOverview, OrphanedItemStats
from app.schemas.user import UserShellSummary
from app.services._config.lookup import (
    configure_config_cache_redis,
    get_config_value,
)
from tests.backend.pytest import mcp_support, test_mcp_administration
from tests.backend.pytest.factories import create_test_risk
from tests.backend.pytest.test_mcp_business import action, apply_once
from tests.backend.pytest.test_mcp_plans import execute, prepare
from tests.backend.pytest.test_mcp_registers import create as create_register_record
from tests.backend.pytest.test_mcp_registers import scenarios as seed_register_scenarios
from tests.backend.pytest.test_orphan_accountability_reassignment import (
    _accountability_scenario,
    _orphan_reassignment_case,
)

pytestmark = pytest.mark.asyncio
deployment = mcp_support.deployment
principals = test_mcp_administration.principals
MCP_DIR = str(Path(__file__).resolve().parents[3] / "backend/app/integrations/mcp")


class _FakeRedis:
    def __init__(self) -> None:
        self.epoch = 0
        self.incr_calls = 0

    async def get(self, key: str) -> bytes | None:
        return str(self.epoch).encode() if self.epoch else None

    async def incr(self, key: str) -> int:
        self.epoch += 1
        self.incr_calls += 1
        return self.epoch


def _statement_lock_info(statement: Any, dialect: Any = None) -> tuple[str, bool, bool, str] | None:
    lock_arg = getattr(statement, "_for_update_arg", None)
    if lock_arg is None:
        return None
    tables: list[str] = []
    for desc in getattr(statement, "column_descriptions", ()) or ():
        entity = desc.get("entity")
        table = getattr(entity, "__table__", None)
        name = getattr(table, "name", None) or getattr(desc.get("expr"), "name", None)
        if name and name not in tables:
            tables.append(str(name))
    if not tables:
        for frm in getattr(statement, "froms", ()) or ():
            name = getattr(frm, "name", None)
            if name and name not in tables:
                tables.append(str(name))
    try:
        sql = str(statement.compile(dialect=dialect)) if dialect is not None else str(statement)
    except Exception:
        sql = repr(statement)
    label = ",".join(tables) or sql
    return label, bool(getattr(lock_arg, "read", False)), bool(getattr(lock_arg, "nowait", False)), sql


def _is_mcp_caller() -> bool:
    for frame in inspect.stack()[2:12]:
        filename = frame.filename
        if filename.startswith(MCP_DIR):
            return not filename.endswith("policy.py")
        if "/app/api/v1/endpoints/" in filename or "/app/services/" in filename:
            return False
    return False


def _record_lock_events(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    real_execute = AsyncSession.execute
    real_get = AsyncSession.get

    async def traced_execute(self: AsyncSession, statement: Any, *args: Any, **kwargs: Any) -> Any:
        dialect = self.bind.dialect if self.bind is not None else None
        info = _statement_lock_info(statement, dialect=dialect)
        if info is not None:
            table, read, nowait, sql = info
            events.append(
                {
                    "source": "mcp" if _is_mcp_caller() else "service",
                    "table": table,
                    "read": read,
                    "nowait": nowait,
                    "sql": sql,
                    "params": args[0] if args else kwargs.get("params"),
                }
            )
        return await real_execute(self, statement, *args, **kwargs)

    async def traced_get(self: AsyncSession, entity: Any, ident: Any, *args: Any, **kwargs: Any) -> Any:
        with_for_update = kwargs.get("with_for_update")
        if with_for_update:
            read = bool(with_for_update.get("read")) if isinstance(with_for_update, dict) else False
            nowait = bool(with_for_update.get("nowait")) if isinstance(with_for_update, dict) else False
            table = getattr(getattr(entity, "__table__", None), "name", getattr(entity, "__name__", str(entity)))
            events.append(
                {
                    "source": "mcp" if _is_mcp_caller() else "service",
                    "table": table,
                    "read": read,
                    "nowait": nowait,
                    "ident": ident,
                }
            )
        return await real_get(self, entity, ident, *args, **kwargs)

    monkeypatch.setattr(AsyncSession, "execute", traced_execute)
    monkeypatch.setattr(AsyncSession, "get", traced_get)
    return events


async def test_preview_takes_zero_mcp_row_locks_and_does_not_bust_caches(
    client_factory, deployment, principals, db_session, test_user_risk_manager, seed_risk_types, monkeypatch
):
    cro, admin, employee = principals["cro"], principals["platform"], principals["employee"]
    config = GlobalConfig(
        key="preview_cache_window",
        value="4",
        value_type="int",
        category="business",
        display_name="Preview cache window",
        is_editable=True,
        min_value=1,
        max_value=20,
    )
    uncat = Department(name="Uncategorised", code="UNCAT")
    db_session.add_all([config, uncat])
    await db_session.flush()
    risk = await create_test_risk(
        db_session,
        department_id=uncat.id,
        owner_id=employee.user.id,
        risk_id_code="UNCAT-PREVIEW",
        name="Preview orphan risk",
    )
    orphan = OrphanedItem(
        item_type="risk",
        item_id=risk.id,
        previous_owner_id=employee.user.id,
        status="pending",
    )
    note = Notification(
        user_id=cro.user.id,
        type=NotificationType.APPROVAL_RESOLVED,
        title="Preview notification",
        message="Must not evict shell cache on preview",
        is_read=False,
    )
    db_session.add_all([orphan, note])
    await db_session.commit()

    fake_redis = _FakeRedis()
    configure_config_cache_redis(fake_redis)
    SHELL_SUMMARY_CACHE.clear()
    ORPHAN_OVERVIEW_CACHE.clear()
    try:
        # Warm all three caches before running MCP previews.
        assert await get_config_value(db_session, config.key) == 4
        shell_key = (cro.user.id, "perm", "preview")
        SHELL_SUMMARY_CACHE.set(
            shell_key,
            UserShellSummary(
                unread_notifications_count=1,
                pending_approvals_count=0,
                questionnaire_inbox_count=0,
                orphan_total_count=1,
                can_view_governance=True,
                generated_at="2026-01-01T00:00:00+00:00",
            ),
        )
        overview_key = (cro.user.id, "overview", "preview")
        ORPHAN_OVERVIEW_CACHE.set(
            overview_key,
            OrphanedItemsOverview(
                stats=OrphanedItemStats(
                    risk_count=1,
                    control_count=0,
                    kri_count=0,
                    threat_count=0,
                    process_count=0,
                    total_count=1,
                ),
                items=[],
                last_scan_at=None,
                scan_status=None,
            ),
        )
        locks = _record_lock_events(monkeypatch)

        async with client_factory(settings=deployment.settings) as client:
            cro_tokens = await cro.link(client)
            admin_tokens = await admin.link(client)
            locks.clear()

            # 1. Config update preview
            cfg_plan = await prepare(
                client, cro, cro_tokens, action("riskhub.update_config", {"value": "7"}, key=config.key)
            )
            assert cfg_plan["state"] == "waiting"
            assert fake_redis.incr_calls == 0

            # 2. Notification read preview
            note_plan = await prepare(
                client, cro, cro_tokens, action("notifications.mark_as_read", notification_id=note.id)
            )
            assert note_plan["state"] == "waiting"
            assert SHELL_SUMMARY_CACHE.get(shell_key) is not None

            # 3. Orphan resolution preview
            orphan_plan = await prepare(
                client,
                cro,
                cro_tokens,
                action(
                    "orphaned_items.resolve_orphan",
                    {
                        "new_owner_id": test_user_risk_manager.id,
                        "department_id": test_user_risk_manager.department_id,
                    },
                    orphan_id=orphan.id,
                ),
            )
            assert orphan_plan["state"] == "waiting"
            assert ORPHAN_OVERVIEW_CACHE.get(overview_key) is not None
            assert SHELL_SUMMARY_CACHE.get(shell_key) is not None

            # 4. Identity update preview
            user_plan = await prepare(
                client,
                admin,
                admin_tokens,
                action("users.update_user", {"name": "Preview Name"}, user_id=employee.user.id),
            )
            assert user_plan["state"] == "waiting"

        # Preview must take zero FOR UPDATE/FOR SHARE locks from MCP pre-locking.
        mcp_locks = [e for e in locks if e["source"] == "mcp"]
        assert mcp_locks == [], mcp_locks
        assert fake_redis.incr_calls == 0
        assert SHELL_SUMMARY_CACHE.get(shell_key) is not None
        assert ORPHAN_OVERVIEW_CACHE.get(overview_key) is not None
    finally:
        configure_config_cache_redis(None)
        SHELL_SUMMARY_CACHE.clear()
        ORPHAN_OVERVIEW_CACHE.clear()


async def test_committed_mcp_execution_invalidates_caches_strictly_post_commit(
    client_factory, deployment, principals, db_session, test_user_risk_manager, seed_risk_types, monkeypatch
):
    from app.integrations.mcp import plans
    from app.models import global_config as global_config_mod

    cro, employee = principals["cro"], principals["employee"]
    config = GlobalConfig(
        key="commit_cache_window",
        value="3",
        value_type="int",
        category="business",
        display_name="Commit cache window",
        is_editable=True,
        min_value=1,
        max_value=20,
    )
    uncat = Department(name="Uncategorised", code="UNCAT")
    db_session.add_all([config, uncat])
    await db_session.flush()
    risk = await create_test_risk(
        db_session,
        department_id=uncat.id,
        owner_id=employee.user.id,
        risk_id_code="UNCAT-COMMIT",
        name="Commit orphan risk",
    )
    orphan = OrphanedItem(
        item_type="risk",
        item_id=risk.id,
        previous_owner_id=employee.user.id,
        status="pending",
    )
    note = Notification(
        user_id=cro.user.id,
        type=NotificationType.APPROVAL_RESOLVED,
        title="Commit notification",
        message="Evict post commit only",
        is_read=False,
    )
    db_session.add_all([orphan, note])
    await db_session.commit()

    fake_redis = _FakeRedis()
    configure_config_cache_redis(fake_redis)
    SHELL_SUMMARY_CACHE.clear()
    ORPHAN_OVERVIEW_CACHE.clear()
    timeline: list[str] = []

    real_commit = plans.commit_service_boundary
    real_invalidate_cfg = global_config_mod.invalidate_config_cache

    async def traced_commit(db: AsyncSession, *, boundary: str) -> None:
        await real_commit(db, boundary=boundary)
        if boundary == "plugin.commit_step":
            timeline.append("commit")

    async def traced_invalidate_cfg(*args: Any, **kwargs: Any) -> None:
        timeline.append("invalidate_config")
        await real_invalidate_cfg(*args, **kwargs)

    monkeypatch.setattr(plans, "commit_service_boundary", traced_commit)
    monkeypatch.setattr(global_config_mod, "invalidate_config_cache", traced_invalidate_cfg)

    try:
        async with client_factory(settings=deployment.settings) as client:
            tokens = await cro.link(client)

            # 1. Config update invalidates strictly after commit via awaited invalidate_config_cache
            await apply_once(client, cro, tokens, action("riskhub.update_config", {"value": "6"}, key=config.key))
            assert timeline == ["commit", "invalidate_config"]
            assert fake_redis.incr_calls == 1

            # 2. Notification read evicts only actor's shell summary strictly after commit
            timeline.clear()
            cro_shell_key = (cro.user.id, "perm", "commit")
            other_shell_key = (employee.user.id, "perm", "commit")
            summary_stub = UserShellSummary(
                unread_notifications_count=1,
                pending_approvals_count=0,
                questionnaire_inbox_count=0,
                orphan_total_count=1,
                can_view_governance=True,
                generated_at="2026-01-01T00:00:00+00:00",
            )
            SHELL_SUMMARY_CACHE.set(cro_shell_key, summary_stub)
            SHELL_SUMMARY_CACHE.set(other_shell_key, summary_stub)
            plan = await prepare(client, cro, tokens, action("notifications.mark_as_read", notification_id=note.id))
            assert SHELL_SUMMARY_CACHE.get(cro_shell_key) is not None
            res = await execute(client, cro, tokens, plan, presented=True)
            assert res["structuredContent"]["state"] == "complete"
            assert timeline == ["commit"]
            assert SHELL_SUMMARY_CACHE.get(cro_shell_key) is None
            assert SHELL_SUMMARY_CACHE.get(other_shell_key) is not None

            # 3. Orphan resolution evicts ORPHAN_OVERVIEW_CACHE + all shell summaries post-commit
            overview_key = (cro.user.id, "overview", "commit")
            ORPHAN_OVERVIEW_CACHE.set(
                overview_key,
                OrphanedItemsOverview(
                    stats=OrphanedItemStats(
                        risk_count=1,
                        control_count=0,
                        kri_count=0,
                        threat_count=0,
                        process_count=0,
                        total_count=1,
                    ),
                    items=[],
                    last_scan_at=None,
                    scan_status=None,
                ),
            )
            await apply_once(
                client,
                cro,
                tokens,
                action(
                    "orphaned_items.resolve_orphan",
                    {
                        "new_owner_id": test_user_risk_manager.id,
                        "department_id": test_user_risk_manager.department_id,
                    },
                    orphan_id=orphan.id,
                ),
            )
            assert ORPHAN_OVERVIEW_CACHE.get(overview_key) is None
            assert SHELL_SUMMARY_CACHE.get(other_shell_key) is None
    finally:
        configure_config_cache_redis(None)
        SHELL_SUMMARY_CACHE.clear()
        ORPHAN_OVERVIEW_CACHE.clear()


async def test_mcp_log_rotation_publishes_and_invalidates_post_commit_and_restores_persisted_prior_on_failure(
    client_factory, deployment, principals, db_session, tmp_path, monkeypatch
):
    from app.core import logging, logging_handlers
    from app.integrations.mcp import plans, platform

    admin = principals["platform"]
    # Seed persisted DB cluster values that differ from stale in-process defaults.
    for key, val in (
        ("app_log_rotation_size_mb", "42"),
        ("app_log_retention_count", "9"),
        ("audit_log_rotation_size_mb", "55"),
        ("audit_log_retention_count", "17"),
    ):
        db_session.add(
            GlobalConfig(
                key=key,
                value=val,
                value_type="int",
                category="system",
                display_name=key,
                is_editable=True,
                min_value=1,
                max_value=500,
            )
        )
    await db_session.commit()

    stale_runtime = {
        "log_level": "INFO",
        "json_console": True,
        "app_rotation_size_mb": 10,
        "app_retention_count": 5,
        "audit_rotation_size_mb": 10,
        "audit_retention_count": 5,
    }
    timeline: list[tuple[str, Any]] = []
    fake_redis = _FakeRedis()
    configure_config_cache_redis(fake_redis)

    monkeypatch.setattr(logging, "get_log_directory", lambda: tmp_path)
    monkeypatch.setattr(logging, "get_active_logging_config", lambda: dict(stale_runtime))
    monkeypatch.setattr(
        logging,
        "reconfigure_log_rotation",
        lambda **kwargs: timeline.append(("reconfigure", kwargs)),
    )
    monkeypatch.setattr(
        logging,
        "configure_logging_from_snapshot",
        lambda snapshot: timeline.append(("restore", snapshot)),
    )
    monkeypatch.setattr(
        logging_handlers,
        "publish_log_rotation_config",
        lambda **kwargs: timeline.append(("publish", kwargs)) or (tmp_path / ".log_rotation_config.json"),
    )

    real_invalidate = platform.invalidate_config_cache
    real_commit = plans.commit_service_boundary

    async def traced_invalidate(*args: Any, **kwargs: Any) -> None:
        timeline.append(("invalidate", None))
        await real_invalidate(*args, **kwargs)

    async def traced_commit(db: AsyncSession, *, boundary: str) -> None:
        await real_commit(db, boundary=boundary)
        if boundary == "plugin.commit_step":
            timeline.append(("commit", None))

    monkeypatch.setattr(platform, "invalidate_config_cache", traced_invalidate)
    monkeypatch.setattr(plans, "commit_service_boundary", traced_commit)

    fields = {
        "app_log_rotation_size_mb": 64,
        "app_log_retention_count": 11,
        "audit_log_rotation_size_mb": 72,
        "audit_log_retention_count": 21,
    }
    try:
        async with client_factory(settings=deployment.settings) as client:
            tokens = await admin.link(client)
            plan = await prepare(client, admin, tokens, action("admin.update_log_config", fields))
            assert plan["state"] == "waiting"
            assert timeline == []
            assert fake_redis.incr_calls == 0

            # Commit failure must restore persisted DB values (42, 9, 55, 17), not stale defaults (10, 5, 10, 5),
            # and must neither publish nor invalidate cache.
            async def failing_commit(db: AsyncSession, *, boundary: str) -> None:
                if boundary == "plugin.commit_step":
                    await db.rollback()
                    raise RuntimeError("simulated commit failure")
                await real_commit(db, boundary=boundary)

            with monkeypatch.context() as patch:
                patch.setattr(plans, "commit_service_boundary", failing_commit)
                with pytest.raises(RuntimeError, match="simulated commit failure"):
                    await execute(client, admin, tokens, plan, confirmed=True)

            assert [step for step, _ in timeline] == ["reconfigure", "restore"]
            restored_snapshot = timeline[-1][1]
            assert restored_snapshot["app_rotation_size_mb"] == 42
            assert restored_snapshot["app_retention_count"] == 9
            assert restored_snapshot["audit_rotation_size_mb"] == 55
            assert restored_snapshot["audit_retention_count"] == 17
            assert fake_redis.incr_calls == 0

            # Now allow commit to succeed and verify strict order: reconfigure -> commit -> publish -> invalidate.
            timeline.clear()
            plan2 = await prepare(client, admin, tokens, action("admin.update_log_config", fields))
            result = await execute(client, admin, tokens, plan2, confirmed=True)
            assert result["structuredContent"]["state"] == "complete"
            assert [step for step, _ in timeline] == ["reconfigure", "commit", "publish", "invalidate"]
            assert timeline[2][1] == {
                "log_directory": tmp_path,
                "app_rotation_size_mb": 64,
                "app_retention_count": 11,
                "audit_rotation_size_mb": 72,
                "audit_retention_count": 21,
            }
            assert fake_redis.incr_calls == 1

            # OSError during publish must warn without failing commit and must still invalidate cache.
            timeline.clear()
            monkeypatch.setattr(
                logging_handlers,
                "publish_log_rotation_config",
                lambda **kwargs: (_ for _ in ()).throw(OSError("disk full")),
            )
            fields2 = {**fields, "app_log_rotation_size_mb": 70}
            plan3 = await prepare(client, admin, tokens, action("admin.update_log_config", fields2))
            result3 = await execute(client, admin, tokens, plan3, confirmed=True)
            assert result3["structuredContent"]["state"] == "complete"
            assert [step for step, _ in timeline] == ["reconfigure", "commit", "invalidate"]
            assert fake_redis.incr_calls == 2
    finally:
        configure_config_cache_redis(None)


async def test_fix_orphan_mappings_sorts_reversed_orphan_ids_deterministically(
    client_factory, deployment, principals, db_session, test_user_risk_manager, seed_risk_types, monkeypatch
):
    from app.integrations.mcp import responsibilities

    admin, employee = principals["platform"], principals["employee"]
    uncat = Department(name="Uncategorised", code="UNCAT")
    db_session.add(uncat)
    await db_session.flush()
    r1 = await create_test_risk(
        db_session,
        department_id=uncat.id,
        owner_id=employee.user.id,
        risk_id_code="UNCAT-A",
        name="First orphan risk",
    )
    r2 = await create_test_risk(
        db_session,
        department_id=uncat.id,
        owner_id=employee.user.id,
        risk_id_code="UNCAT-B",
        name="Second orphan risk",
    )
    o1 = OrphanedItem(
        item_type="risk",
        item_id=r1.id,
        previous_owner_id=employee.user.id,
        status="pending",
    )
    o2 = OrphanedItem(
        item_type="risk",
        item_id=r2.id,
        previous_owner_id=employee.user.id,
        status="pending",
    )
    db_session.add_all([o1, o2])
    await db_session.commit()
    low_id, high_id = sorted([o1.id, o2.id])

    seen_orders: list[list[int]] = []
    current_batch: list[int] = []
    real_row = responsibilities._row

    async def traced_row(
        db: AsyncSession, context: Any, actor: User, fields: dict, *, admin: bool
    ) -> tuple[dict, dict]:
        current_batch.append(fields["orphan_id"])
        return await real_row(db, context, actor, fields, admin=admin)

    monkeypatch.setattr(responsibilities, "_row", traced_row)

    target_fields = {
        "new_owner_id": test_user_risk_manager.id,
        "department_id": test_user_risk_manager.department_id,
    }
    reversed_step = action(
        "admin.fix_orphan_mappings",
        {
            "resolutions": [
                {**target_fields, "orphan_id": high_id},
                {**target_fields, "orphan_id": low_id},
            ]
        },
    )
    duplicate_step = action(
        "admin.fix_orphan_mappings",
        {
            "resolutions": [
                {**target_fields, "orphan_id": low_id},
                {**target_fields, "orphan_id": low_id},
            ]
        },
    )

    async with client_factory(settings=deployment.settings) as client:
        tokens = await admin.link(client)
        assert (await prepare(client, admin, tokens, duplicate_step))["state"] == "blocked"

        current_batch.clear()
        plan = await prepare(client, admin, tokens, reversed_step)
        assert plan["state"] == "waiting", plan
        seen_orders.append(list(current_batch))

        current_batch.clear()
        result = await execute(client, admin, tokens, plan, confirmed=True)
        assert result["structuredContent"]["state"] == "complete", result
        # _recheck + release evaluate both run _row in ascending order.
        assert current_batch == [low_id, high_id, low_id, high_id]
        assert seen_orders == [[low_id, high_id]]

    for orphan_row, risk_row in ((o1, r1), (o2, r2)):
        await db_session.refresh(orphan_row)
        await db_session.refresh(risk_row)
        assert orphan_row.status == "resolved"
        assert risk_row.owner_id == test_user_risk_manager.id


async def test_release_lock_ordering_respects_wave4a_canonical_hierarchy_for_identity_register_and_orphan(
    client_factory, deployment, principals, db_session, test_user_risk_manager, test_department, monkeypatch
):
    admin, cro, employee = principals["platform"], principals["cro"], principals["employee"]
    await seed_register_scenarios(db_session)
    await _accountability_scenario(db_session)
    process, orphan, replacement, _ = await _orphan_reassignment_case(
        db_session,
        item_type="process",
        test_department=test_department,
        test_user_cro=cro.user,
        test_user_employee=employee.user,
        test_user_risk_manager=test_user_risk_manager,
    )

    async with client_factory(settings=deployment.settings) as client:
        admin_tokens = await admin.link(client)
        cro_tokens = await cro.link(client)

        # Create two assets and link them so we can delete from the HIGHER-ID asset.
        a1 = await create_register_record(client, cro, "asset", name="Canonical Asset Low")
        a2 = await create_register_record(client, cro, "asset", name="Canonical Asset High")
        low_asset_id, high_asset_id = sorted([a1["id"], a2["id"]])
        created_link = await client.post(
            f"/api/v1/assets/{high_asset_id}/asset-links",
            headers=cro.headers,
            json={
                "dependent_asset_id": high_asset_id,
                "supporting_asset_id": low_asset_id,
                "request_reason": "Link for lock order test",
            },
        )
        assert created_link.status_code in (200, 201), created_link.text
        link_id = created_link.json()["id"]

        locks = _record_lock_events(monkeypatch)

        # 1. Identity update release: zero MCP User/PluginConnection locks before dispatch;
        #    MCP's only User/PluginConnection lock is FOR SHARE NOWAIT post-dispatch.
        locks.clear()
        await apply_once(
            client,
            admin,
            admin_tokens,
            action("users.update_user", {"name": "Canonical Identity Name"}, user_id=employee.user.id),
        )
        service_user_idx = next(i for i, e in enumerate(locks) if e["source"] == "service" and "users" in e["table"])
        pre_dispatch_mcp_locks = [
            e for e in locks[:service_user_idx] if e["source"] == "mcp" and e["table"] != "plugin_plans"
        ]
        assert pre_dispatch_mcp_locks == [], pre_dispatch_mcp_locks
        post_dispatch_actor_locks = [
            e
            for e in locks[service_user_idx:]
            if e["source"] == "mcp" and e["table"] in {"users", "plugin_connections"}
        ]
        assert post_dispatch_actor_locks
        assert all(e["read"] and e["nowait"] for e in post_dispatch_actor_locks), post_dispatch_actor_locks

        # 2. Asset-Asset link deletion from higher-ID asset:
        #    zero MCP pre-dispatch locks on assets/links; service locks Asset(ORDER BY id) -> AssetAssetLink.
        locks.clear()
        await apply_once(
            client,
            cro,
            cro_tokens,
            action("assets.delete_asset_asset_link", asset_id=high_asset_id, link_id=link_id),
        )
        first_service_asset_idx = next(
            i for i, e in enumerate(locks) if e["source"] == "service" and e["table"] == "assets"
        )
        pre_asset_mcp_locks = [
            e
            for e in locks[:first_service_asset_idx]
            if e["source"] == "mcp" and e["table"] in {"assets", "asset_asset_links", "users", "plugin_connections"}
        ]
        assert pre_asset_mcp_locks == [], pre_asset_mcp_locks
        assert not await db_session.get(AssetAssetLink, link_id)

        # 3. Orphaned process resolution:
        #    zero MCP pre-dispatch locks on orphaned_items/processes/departments/users;
        #    service locks Department -> Process -> OrphanedItem in canonical order.
        locks.clear()
        await apply_once(
            client,
            cro,
            cro_tokens,
            action(
                "orphaned_items.resolve_orphan",
                {
                    "new_owner_id": replacement,
                    "department_id": test_department.id,
                    "request_reason": "Canonical orphan lock order verification",
                },
                orphan_id=orphan.id,
            ),
            outcome="pending",
        )
        service_tables = [e["table"] for e in locks if e["source"] == "service"]
        assert "departments" in service_tables and "processes" in service_tables and "orphaned_items" in service_tables
        dept_idx = service_tables.index("departments")
        proc_idx = service_tables.index("processes")
        orphan_idx = service_tables.index("orphaned_items")
        assert dept_idx < proc_idx < orphan_idx
        pre_orphan_mcp_locks = [
            e
            for e in locks[: next(i for i, e in enumerate(locks) if e["source"] == "service")]
            if e["source"] == "mcp" and e["table"] in {"orphaned_items", "processes", "departments", "users"}
        ]
        assert pre_orphan_mcp_locks == [], pre_orphan_mcp_locks


async def test_verify_actor_for_commit_nowait_contention_fails_closed_without_committing(
    client_factory, deployment, principals, db_session, seed_risk_types, monkeypatch
):
    cro = principals["cro"]
    risk = await create_test_risk(
        db_session,
        department_id=cro.user.department_id,
        owner_id=cro.user.id,
        risk_id_code="R-NOWAIT-1",
        name="Original title",
    )
    async with client_factory(settings=deployment.settings) as client:
        tokens = await cro.link(client)
        plan = await prepare(
            client, cro, tokens, action("risks.update_risk", {"name": "Contended title"}, risk_id=risk.id)
        )
        assert plan["state"] == "waiting"

        real_execute = AsyncSession.execute

        async def simulate_55p03(self: AsyncSession, statement: Any, *args: Any, **kwargs: Any) -> Any:
            info = _statement_lock_info(statement)
            if info is not None and info[0] == "users" and info[1] and info[2]:
                raise DBAPIError(
                    "SELECT users FOR SHARE NOWAIT",
                    {},
                    SimpleNamespace(sqlstate="55P03"),
                )
            return await real_execute(self, statement, *args, **kwargs)

        monkeypatch.setattr(AsyncSession, "execute", simulate_55p03)
        res = await execute(client, cro, tokens, plan, confirmed=True)
        assert res["isError"]
        assert "structuredContent" not in res
        await db_session.refresh(risk)
        assert risk.name == "Original title"
        assert not await db_session.scalar(select(PluginReceipt))
        assert not await db_session.scalar(select(ActivityLog).where(ActivityLog.entity_id == risk.id))
