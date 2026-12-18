from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.activity_logger import log_activity
from app.core.config import Settings
from app.core.datetime_utils import utc_now
from app.core.exceptions import NotFoundError
from app.core.external_identity_policy import require_external_directory
from app.core.identity_policy import projected_account_active
from app.core.permissions import is_platform_admin
from app.models import User
from app.models.activity_log import ActivityAction, ActivityEntityType
from app.services._auth_session_workflow.authority import invalidate_user_sessions, revoke_user_refresh_tokens
from app.services._directory_identity import DirectoryIdentityConflictError, apply_directory_profile
from app.services._identity_authority_lock import lock_identity_transition
from app.services._org_chart import acquire_org_chart_lock, clear_manager_references_for_inactive_user
from app.services._orphaned_items import flag_orphaned_items
from app.services.directory_provider_service import (
    DirectoryProviderError,
    DirectoryProviderService,
    DirectoryProviderUnavailableError,
    DirectoryUserNotFoundError,
)
from app.services.transaction_boundary import commit_service_boundary


async def _release_clean_read_transaction(db: AsyncSession) -> None:
    sync_session = getattr(db, "sync_session", None)
    if (
        getattr(sync_session, "join_transaction_mode", None) != "create_savepoint"
        and db.in_transaction()
        and not db.in_nested_transaction()
        and not db.new
        and not db.dirty
        and not db.deleted
    ):
        await commit_service_boundary(db, boundary="identity_access.directory_check_read")


class ADDeprovisionService:
    """Directory deprovision checks and automatic local-account remediation."""

    DEPROVISION_REASON = "ad_deprovision"  # legacy marker kept for backwards compatibility
    DEPROVISION_REASON_MISSING = "missing"
    DEPROVISION_REASON_DIRECTORY_DISABLED = "directory_disabled"
    AUTO_DEPROVISION_REASONS = frozenset(
        {
            DEPROVISION_REASON,
            DEPROVISION_REASON_MISSING,
            DEPROVISION_REASON_DIRECTORY_DISABLED,
        }
    )

    @classmethod
    async def check_user_by_id(
        cls,
        db: AsyncSession,
        *,
        user_id: int,
        settings: Settings,
        actor: User | None = None,
        trigger: str = "manual_check_user",
    ) -> dict[str, Any]:
        require_external_directory(settings)
        snapshot = (
            await db.execute(select(User.id, User.email, User.external_id).where(User.id == user_id))
        ).one_or_none()
        if snapshot is None:
            raise ValueError("User not found")
        target_id, target_email, target_external_id = snapshot
        await _release_clean_read_transaction(db)

        async with DirectoryProviderService(settings) as provider:
            result = await cls._check_user_snapshot(
                db,
                user_id=target_id,
                user_email=target_email,
                expected_external_id=target_external_id,
                provider=provider,
                settings=settings,
                actor=actor,
                trigger=trigger,
            )
        await commit_service_boundary(db, boundary="identity_access.directory_check")
        return result

    @classmethod
    async def check_all_users(
        cls,
        db: AsyncSession,
        *,
        settings: Settings,
        actor: User | None = None,
        trigger: str = "manual_check_all",
    ) -> dict[str, Any]:
        require_external_directory(settings)
        user_snapshots = list(
            (
                await db.execute(
                    select(User.id, User.email, User.external_id)
                    .where(User.external_id.is_not(None))
                    .order_by(User.id.asc())
                )
            ).all()
        )
        await _release_clean_read_transaction(db)

        results: list[dict[str, Any]] = []
        async with DirectoryProviderService(settings) as provider:
            for target_id, target_email, target_external_id in user_snapshots:
                outcome = await cls._check_user_snapshot(
                    db,
                    user_id=target_id,
                    user_email=target_email,
                    expected_external_id=target_external_id,
                    provider=provider,
                    settings=settings,
                    actor=actor,
                    trigger=trigger,
                )
                results.append(outcome)
                # Release identity/User locks before the next external directory call.
                await commit_service_boundary(db, boundary="identity_access.directory_check")
        return {
            "checked": len(results),
            "deprovisioned": sum(1 for item in results if item["status"] == "deprovisioned"),
            "active": sum(1 for item in results if item["status"] == "active"),
            "suspended": sum(1 for item in results if item["status"] == "suspended"),
            "inactive": sum(1 for item in results if item["status"] == "inactive"),
            "errors": sum(1 for item in results if item["status"] == "error"),
            "skipped": sum(1 for item in results if item["status"] == "skipped"),
            "results": results,
        }

    @classmethod
    async def deprovision_user(
        cls,
        db: AsyncSession,
        *,
        user: User,
        actor: User | None,
        trigger: str,
        sync_status: str,
        deprovision_reason: str,
        settings: Settings,
        expected_external_id: str | None = None,
    ) -> dict[str, Any]:
        require_external_directory(settings)
        return await cls._deprovision_user(
            db,
            settings=settings,
            user=user,
            actor=actor,
            trigger=trigger,
            sync_status=sync_status,
            deprovision_reason=deprovision_reason,
            expected_external_id=expected_external_id,
        )

    @classmethod
    async def _check_user(
        cls,
        db: AsyncSession,
        *,
        user: User,
        provider: DirectoryProviderService,
        settings: Settings,
        actor: User | None,
        trigger: str,
    ) -> dict[str, Any]:
        target_id = user.id
        target_email = user.email
        target_external_id = user.external_id
        await _release_clean_read_transaction(db)
        return await cls._check_user_snapshot(
            db,
            user_id=target_id,
            user_email=target_email,
            expected_external_id=target_external_id,
            provider=provider,
            settings=settings,
            actor=actor,
            trigger=trigger,
        )

    @classmethod
    async def _check_user_snapshot(
        cls,
        db: AsyncSession,
        *,
        user_id: int,
        user_email: str,
        expected_external_id: str | None,
        provider: DirectoryProviderService,
        settings: Settings,
        actor: User | None,
        trigger: str,
    ) -> dict[str, Any]:
        require_external_directory(settings)
        now = utc_now()
        if not expected_external_id:
            try:
                user = await lock_identity_transition(db, user_id=user_id, actor=actor, settings=settings)
            except NotFoundError:
                return {
                    "user_id": user_id,
                    "email": user_email,
                    "status": "skipped",
                    "reason": "user_not_found",
                    "revoked_sessions": 0,
                    "orphaned_items_flagged": 0,
                }
            user.directory_sync_status = "skipped"
            db.add(user)
            return {
                "user_id": user.id,
                "email": user.email,
                "status": "skipped",
                "reason": "missing_external_id",
                "revoked_sessions": 0,
                "orphaned_items_flagged": 0,
            }

        try:
            remote_user = await provider.get_user(expected_external_id)
        except DirectoryUserNotFoundError:
            try:
                user = await lock_identity_transition(db, user_id=user_id, actor=actor, settings=settings)
            except NotFoundError:
                return {
                    "user_id": user_id,
                    "email": user_email,
                    "status": "skipped",
                    "reason": "user_not_found",
                    "revoked_sessions": 0,
                    "orphaned_items_flagged": 0,
                }
            if user.external_id != expected_external_id:
                return {
                    "user_id": user.id,
                    "email": user.email,
                    "status": "error",
                    "reason": "identity_changed",
                    "revoked_sessions": 0,
                    "orphaned_items_flagged": 0,
                }
            if not user.local_suspended and not user.restore_quarantined and user.has_active_break_glass(now=now):
                user.directory_last_checked_at = now
                user.directory_sync_status = "missing"
                user.deprovisioned_at = user.deprovisioned_at or now
                user.deprovision_reason = cls.DEPROVISION_REASON_MISSING
                db.add(user)
                return {
                    "user_id": user.id,
                    "email": user.email,
                    "status": "active",
                    "reason": "break_glass_override",
                    "revoked_sessions": 0,
                    "orphaned_items_flagged": 0,
                }
            return await cls._deprovision_user(
                db,
                settings=settings,
                user=user,
                actor=actor,
                trigger=trigger,
                sync_status="missing",
                deprovision_reason=cls.DEPROVISION_REASON_MISSING,
                expected_external_id=expected_external_id,
            )
        except DirectoryProviderUnavailableError as exc:
            try:
                user = await lock_identity_transition(db, user_id=user_id, actor=actor, settings=settings)
            except NotFoundError:
                return {
                    "user_id": user_id,
                    "email": user_email,
                    "status": "skipped",
                    "reason": "user_not_found",
                    "revoked_sessions": 0,
                    "orphaned_items_flagged": 0,
                }
            user.directory_last_checked_at = now
            user.directory_sync_status = "provider_unavailable"
            db.add(user)
            return {
                "user_id": user.id,
                "email": user.email,
                "status": "error",
                "reason": f"provider_unavailable:{exc}",
                "revoked_sessions": 0,
                "orphaned_items_flagged": 0,
            }
        except DirectoryProviderError as exc:
            try:
                user = await lock_identity_transition(db, user_id=user_id, actor=actor, settings=settings)
            except NotFoundError:
                return {
                    "user_id": user_id,
                    "email": user_email,
                    "status": "skipped",
                    "reason": "user_not_found",
                    "revoked_sessions": 0,
                    "orphaned_items_flagged": 0,
                }
            user.directory_last_checked_at = now
            user.directory_sync_status = "provider_error"
            db.add(user)
            return {
                "user_id": user.id,
                "email": user.email,
                "status": "error",
                "reason": f"provider_error:{exc}",
                "revoked_sessions": 0,
                "orphaned_items_flagged": 0,
            }

        try:
            user = await lock_identity_transition(db, user_id=user_id, actor=actor, settings=settings)
        except NotFoundError:
            return {
                "user_id": user_id,
                "email": user_email,
                "status": "skipped",
                "reason": "user_not_found",
                "revoked_sessions": 0,
                "orphaned_items_flagged": 0,
            }
        if user.external_id != expected_external_id or remote_user.external_id != expected_external_id:
            return {
                "user_id": user.id,
                "email": user.email,
                "status": "error",
                "reason": "identity_changed",
                "revoked_sessions": 0,
                "orphaned_items_flagged": 0,
            }
        previous_email = user.email
        user.directory_last_checked_at = now
        user.directory_last_seen_at = now
        if not remote_user.account_enabled:
            try:
                await apply_directory_profile(
                    db,
                    user=user,
                    directory_user=remote_user,
                    sync_business_role=settings.entra_business_role_enabled,
                )
            except DirectoryIdentityConflictError:
                user.directory_sync_status = "directory_disabled"
                db.add(user)
            if not user.local_suspended and not user.restore_quarantined and user.has_active_break_glass(now=now):
                revoked_sessions = 0
                if user.email != previous_email:
                    revoked_sessions = await invalidate_user_sessions(
                        db=db,
                        user=user,
                        reason="directory_email_changed",
                        now=now,
                    )
                user.deprovisioned_at = user.deprovisioned_at or now
                user.deprovision_reason = cls.DEPROVISION_REASON_DIRECTORY_DISABLED
                db.add(user)
                return {
                    "user_id": user.id,
                    "email": user.email,
                    "status": "active",
                    "reason": "break_glass_override",
                    "revoked_sessions": revoked_sessions,
                    "orphaned_items_flagged": 0,
                }
            return await cls._deprovision_user(
                db,
                settings=settings,
                user=user,
                actor=actor,
                trigger=trigger,
                sync_status="directory_disabled",
                deprovision_reason=cls.DEPROVISION_REASON_DIRECTORY_DISABLED,
                expected_external_id=expected_external_id,
            )

        try:
            await apply_directory_profile(
                db,
                user=user,
                directory_user=remote_user,
                sync_business_role=settings.entra_business_role_enabled,
            )
        except DirectoryIdentityConflictError as exc:
            user.directory_sync_status = "identity_conflict"
            db.add(user)
            return {
                "user_id": user.id,
                "email": user.email,
                "status": "error",
                "reason": f"identity_conflict:{exc}",
                "revoked_sessions": 0,
                "orphaned_items_flagged": 0,
            }
        was_active = user.is_active
        email_changed = user.email != previous_email
        if user.deprovision_reason in cls.AUTO_DEPROVISION_REASONS:
            user.deprovisioned_at = None
            user.deprovision_reason = None
            user.is_active = projected_account_active(user, settings=settings)
        elif user.local_suspended:
            user.is_active = False
        revoked_sessions = 0
        if was_active != user.is_active or email_changed:
            invalidation_reason = (
                "directory_eligibility_changed" if was_active != user.is_active else "directory_email_changed"
            )
            revoked_sessions = await invalidate_user_sessions(db=db, user=user, reason=invalidation_reason, now=now)
            await log_activity(
                db=db,
                actor=actor,
                action=ActivityAction.UPDATE,
                entity_type=ActivityEntityType.USER,
                entity_id=user.id,
                entity_name=user.name,
                description=f"Directory identity/eligibility changed (revoked_sessions={revoked_sessions})",
                changes={"event_type": invalidation_reason, "revoke_count": revoked_sessions},
            )
        user.break_glass_expires_at = None
        user.break_glass_reason = None
        user.break_glass_granted_by_user_id = None
        db.add(user)
        return {
            "user_id": user.id,
            "email": user.email,
            "status": "active" if user.is_active else "suspended" if user.local_suspended else "inactive",
            "reason": "local_suspension" if user.local_suspended else None,
            "revoked_sessions": revoked_sessions,
            "orphaned_items_flagged": 0,
        }

    @classmethod
    async def _deprovision_user(
        cls,
        db: AsyncSession,
        *,
        user: User,
        actor: User | None,
        trigger: str,
        sync_status: str,
        deprovision_reason: str,
        settings: Settings,
        expected_external_id: str | None = None,
    ) -> dict[str, Any]:
        try:
            user = await lock_identity_transition(db, user_id=user.id, actor=actor, settings=settings)
        except NotFoundError:
            return {
                "user_id": user.id,
                "email": user.email,
                "status": "skipped",
                "reason": "user_not_found",
                "revoked_sessions": 0,
                "orphaned_items_flagged": 0,
            }
        if expected_external_id is not None and user.external_id != expected_external_id:
            return {
                "user_id": user.id,
                "email": user.email,
                "status": "error",
                "reason": "identity_changed",
                "revoked_sessions": 0,
                "orphaned_items_flagged": 0,
            }
        authority_changed = bool(user.is_active or user.deprovision_reason != deprovision_reason)
        now = utc_now()
        user.directory_sync_status = sync_status
        user.deprovisioned_at = user.deprovisioned_at or now
        user.deprovision_reason = deprovision_reason

        user.is_active = False
        user.break_glass_expires_at = None
        user.break_glass_reason = None
        user.break_glass_granted_by_user_id = None
        user.directory_last_checked_at = now
        await acquire_org_chart_lock(db)
        await clear_manager_references_for_inactive_user(db, user_id=user.id, actor=actor)
        db.add(user)

        if authority_changed:
            revoked_sessions = await invalidate_user_sessions(
                db=db, user=user, reason=f"{deprovision_reason}:{trigger}", now=now
            )
        else:
            revoked_sessions = await revoke_user_refresh_tokens(
                db=db, user_id=user.id, reason=f"{deprovision_reason}:{trigger}", now=now
            )

        orphaned_items = await flag_orphaned_items(db, user.id)
        orphan_count = len(orphaned_items)

        if is_platform_admin(user):
            from app.services._identity_access_lifecycle import effective_platform_admin_ids

            if not await effective_platform_admin_ids(db):
                incident_description = (
                    "Platform administrator unavailable after upstream revocation; operator recovery required"
                )
                await log_activity(
                    db=db,
                    actor=actor,
                    action=ActivityAction.UPDATE,
                    entity_type=ActivityEntityType.USER,
                    entity_id=user.id,
                    entity_name=user.name,
                    changes={"event_type": "platform_admin_unavailable"},
                    safe_description=incident_description,
                    safe_description_siem=incident_description,
                )

        await log_activity(
            db=db,
            actor=actor,
            action=ActivityAction.UPDATE,
            entity_type=ActivityEntityType.USER,
            entity_id=user.id,
            entity_name=user.name,
            description=(
                f"User auto-deactivated due to directory deprovision "
                f"(reason={deprovision_reason}, trigger={trigger}, revoked_sessions={revoked_sessions})"
            ),
            changes={"event_type": "directory_deprovisioned", "revoke_count": revoked_sessions},
        )
        return {
            "user_id": user.id,
            "email": user.email,
            "status": "deprovisioned",
            "reason": deprovision_reason,
            "revoked_sessions": revoked_sessions,
            "orphaned_items_flagged": orphan_count,
        }
