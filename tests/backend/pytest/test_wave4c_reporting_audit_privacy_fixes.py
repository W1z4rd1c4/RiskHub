"""Targeted regression tests for Wave 4C historical reporting, export, audit, snapshot, and privacy fixes."""

from __future__ import annotations

import csv
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path

import pytest
from app.core._snapshot_metrics.approvals import count_pending_approvals
from app.core._snapshot_metrics.kri import count_risks_without_kri
from app.core._snapshot_metrics.risk_control import calculate_control_coverage
from app.core.activity_redaction import REDACTED_VALUE, sanitize_changes
from app.core.logging_runtime import tail_log_file_runtime
from app.core.snapshot_service import capture_current_quarter_snapshots_for_committee
from app.models import (
    ActivityLog,
    ApprovalRequest,
    ControlExecution,
    Department,
    Permission,
    Role,
    RolePermission,
    User,
)
from app.models.activity_log import ActivityAction, ActivityEntityType
from app.models.approval_request import ApprovalActionType, ApprovalResourceType, ApprovalStatus
from app.models.control import ControlStatus
from app.models.control_execution import ExecutionResult
from app.models.kri_history import KRIValueHistory
from app.models.risk import ControlRiskLink
from app.models.user import AccessScope
from app.services._ict_register_lifecycle.derivation import (
    IctRegisterGraph,
    VendorContractInput,
    VendorDerivationInput,
    derive_ict_register,
)
from app.services._ict_register_lifecycle.roi_readiness import (
    RoiRegisterSupplement,
    derive_roi_readiness,
)
from app.services._ict_register_reference.parameters import ICT_WORKBOOK_PARAMETERS, IctWorkbookParameterSet
from app.services._quarterly_comparison.period_metrics import get_quarter_period_metrics
from app.services._reporting import tabular
from app.services._vendor_governance.reports import _safe_replaceability_regulatory_value
from app.services.vendor_reporting_service import VendorReportingService
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tests.backend.pytest.factories import create_test_control, create_test_kri, create_test_risk, create_test_vendor


def _parse_csv(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(StringIO(text)))


@pytest.mark.asyncio
async def test_critical1_kri_straddling_recovers_redacted_last_period_end_from_history(
    auth_client: AsyncClient,
    db_session: AsyncSession,
    test_department: Department,
    test_user: User,
):
    pre_cutoff = datetime.now(UTC) - timedelta(days=30)
    as_of = (datetime.now(UTC) - timedelta(days=5)).date()
    historical_period_end = as_of - timedelta(days=10)
    future_period_end = as_of + timedelta(days=2)

    risk = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user.id,
        risk_id_code="R-STRADDLE",
        overrides={"created_at": pre_cutoff},
    )
    kri = await create_test_kri(
        db_session,
        risk_id=risk.id,
        metric_name="Straddling KRI",
        overrides={
            "current_value": 99.0,
            "lower_limit": 0.0,
            "upper_limit": 80.0,
            "last_period_end": future_period_end,
            "created_at": pre_cutoff,
        },
    )
    db_session.add(
        KRIValueHistory(
            kri_id=kri.id,
            value=42.0,
            lower_limit=0.0,
            upper_limit=80.0,
            unit="%",
            breach_status="within",
            period_start=historical_period_end - timedelta(days=29),
            period_end=historical_period_end,
            recorded_at=datetime.combine(historical_period_end, datetime.min.time(), tzinfo=UTC),
        )
    )
    # Post-cutoff submission redacts last_period_end in ActivityLog per privacy contract.
    db_session.add(
        ActivityLog(
            entity_type=ActivityEntityType.KRI.value,
            entity_id=kri.id,
            entity_name=kri.metric_name,
            action=ActivityAction.UPDATE.value,
            actor_id=test_user.id,
            actor_name=test_user.name,
            department_id=test_department.id,
            changes={"last_period_end": {"old": REDACTED_VALUE, "new": REDACTED_VALUE}},
            description="Post-cutoff KRI submission",
            created_at=datetime.now(UTC),
        )
    )
    await db_session.commit()

    response = await auth_client.get(
        "/api/v1/reports/kris/export",
        params={"format": "csv", "as_of_date": as_of.isoformat()},
    )
    assert response.status_code == 200, response.text
    rows = _parse_csv(response.text)
    row = next((item for item in rows if item["Metric"] == "Straddling KRI"), None)
    assert row is not None
    assert row["Current Value"] == "42.0"
    assert row["Breach"] == "within"


@pytest.mark.asyncio
async def test_critical1_vendor_redacted_booleans_and_codes_do_not_invert_or_corrupt(
    auth_client: AsyncClient,
    db_session: AsyncSession,
    test_department: Department,
    test_user: User,
):
    sanitized = sanitize_changes(
        "vendor",
        {
            "dora_relevant": {"old": False, "new": True},
            "is_significant_vendor": {"old": False, "new": True},
            "risk_score_1_5": {"old": 2, "new": 4},
            "country": {"old": "CZ", "new": "DE"},
            "outsourcing_owner_user_id": {"old": 1, "new": 2},
        },
    )
    assert sanitized.changes is not None
    assert sanitized.changes["dora_relevant"] == {"old": False, "new": True}
    assert sanitized.changes["is_significant_vendor"] == {"old": False, "new": True}
    assert sanitized.changes["risk_score_1_5"] == {"old": 2, "new": 4}
    assert sanitized.changes["country"] == {"old": REDACTED_VALUE, "new": REDACTED_VALUE}
    assert sanitized.changes["outsourcing_owner_user_id"] == {"old": REDACTED_VALUE, "new": REDACTED_VALUE}

    pre_cutoff = datetime.now(UTC) - timedelta(days=10)
    vendor = await create_test_vendor(
        db_session,
        department_id=test_department.id,
        owner_id=test_user.id,
        name="Redacted Legacy Vendor",
        overrides={
            "dora_relevant": True,
            "is_significant_vendor": True,
            "vendor_type": "ict",
            "country": "CZ",
            "created_at": pre_cutoff,
        },
    )
    db_session.add(
        ActivityLog(
            entity_type=ActivityEntityType.VENDOR.value,
            entity_id=vendor.id,
            entity_name=vendor.name,
            action=ActivityAction.UPDATE.value,
            actor_id=test_user.id,
            actor_name=test_user.name,
            department_id=test_department.id,
            changes={
                "dora_relevant": {"old": REDACTED_VALUE, "new": REDACTED_VALUE},
                "is_significant_vendor": {"old": REDACTED_VALUE, "new": REDACTED_VALUE},
                "vendor_type": {"old": REDACTED_VALUE, "new": "ict"},
                "country": {"old": REDACTED_VALUE, "new": REDACTED_VALUE},
                "outsourcing_owner_user_id": {"old": REDACTED_VALUE, "new": REDACTED_VALUE},
            },
            description="Pre-fix redacted vendor update",
            created_at=datetime.now(UTC),
        )
    )
    await db_session.commit()

    yesterday = (datetime.now(UTC) - timedelta(days=1)).date().isoformat()
    response = await auth_client.get(
        "/api/v1/reports/vendors/export",
        params={"format": "csv", "as_of_date": yesterday},
    )
    assert response.status_code == 200, response.text
    row = next(item for item in _parse_csv(response.text) if item["Name"] == "Redacted Legacy Vendor")
    assert row["DORA Relevant"] == ""
    assert row["Significant"] == ""
    assert row["Type Code"] == ""
    assert row["country Code"] == ""
    assert row["Owner"] == ""


@pytest.mark.asyncio
async def test_critical2_historical_control_export_excludes_future_executions(
    auth_client: AsyncClient,
    db_session: AsyncSession,
    test_department: Department,
    test_user: User,
):
    pre_cutoff = datetime.now(UTC) - timedelta(days=10)
    as_of = (datetime.now(UTC) - timedelta(days=2)).date()

    ctrl_both = await create_test_control(
        db_session,
        department_id=test_department.id,
        owner_id=test_user.id,
        name="Control With Past And Future Exec",
        overrides={"created_at": pre_cutoff},
    )
    ctrl_future_only = await create_test_control(
        db_session,
        department_id=test_department.id,
        owner_id=test_user.id,
        name="Control With Future Only Exec",
        overrides={"created_at": pre_cutoff},
    )
    db_session.add_all(
        [
            ControlExecution(
                control_id=ctrl_both.id,
                executed_by_id=test_user.id,
                executed_at=datetime.now(UTC) - timedelta(days=4),
                result=ExecutionResult.passed.value,
            ),
            ControlExecution(
                control_id=ctrl_both.id,
                executed_by_id=test_user.id,
                executed_at=datetime.now(UTC),
                result=ExecutionResult.failed.value,
            ),
            ControlExecution(
                control_id=ctrl_future_only.id,
                executed_by_id=test_user.id,
                executed_at=datetime.now(UTC),
                result=ExecutionResult.failed.value,
            ),
        ]
    )
    await db_session.commit()

    response = await auth_client.get(
        "/api/v1/reports/controls/export",
        params={"format": "csv", "as_of_date": as_of.isoformat()},
    )
    assert response.status_code == 200, response.text
    rows_by_name = {item["Name"]: item for item in _parse_csv(response.text)}

    assert rows_by_name["Control With Past And Future Exec"]["Latest Execution Result"] == "passed"
    assert rows_by_name["Control With Past And Future Exec"]["Monitoring Status"] == "passed"
    assert rows_by_name["Control With Future Only Exec"]["Latest Execution Result"] == ""
    assert rows_by_name["Control With Future Only Exec"]["Monitoring Status"] == "new"


@pytest.mark.asyncio
async def test_high1_admin_operational_logs_isolates_platform_events_strips_email_and_validates(
    auth_client: AsyncClient,
    db_session: AsyncSession,
    test_department: Department,
    test_user: User,
):
    db_session.add_all(
        [
            ActivityLog(
                entity_type=ActivityEntityType.RISK.value,
                entity_id=101,
                entity_name="Confidential Risk",
                action=ActivityAction.CREATE.value,
                actor_id=test_user.id,
                actor_name=test_user.name,
                department_id=test_department.id,
                description="Business risk event",
                created_at=datetime.now(UTC),
            ),
            ActivityLog(
                entity_type=ActivityEntityType.USER.value,
                entity_id=test_user.id,
                entity_name=f"USER-{test_user.id}",
                action=ActivityAction.LOGIN.value,
                actor_id=test_user.id,
                actor_name=test_user.name,
                department_id=test_department.id,
                description="Platform auth event",
                created_at=datetime.now(UTC),
            ),
        ]
    )
    await db_session.commit()

    ok = await auth_client.get("/api/v1/admin/logs")
    assert ok.status_code == 200, ok.text
    items = ok.json()
    assert isinstance(items, list)
    assert all(item["entity_type"] in {"user", "role", "config", "department"} for item in items)
    assert any(item["entity_type"] == "user" for item in items)
    assert all(item["user_email"] is None for item in items)

    assert (await auth_client.get("/api/v1/admin/logs", params={"limit": -1})).status_code == 422
    assert (await auth_client.get("/api/v1/admin/logs", params={"limit": 501})).status_code == 422
    assert (await auth_client.get("/api/v1/admin/logs", params={"event_type": "not_an_action"})).status_code == 422


@pytest.mark.asyncio
async def test_high2_csv_formula_whitespace_neutralization_and_no_store_headers(
    auth_client: AsyncClient,
    db_session: AsyncSession,
    test_department: Department,
    test_user: User,
):
    csv_bytes = tabular.generate_tabular_csv(
        [" =Header", "Normal"],
        [[" =CMD()", "\t=1+1"], ["\n+2+2", "  -3+3"], [" @SUM(A1)", "\rplain"]],
    )
    parsed = list(csv.reader(StringIO(csv_bytes.decode("utf-8"))))
    assert parsed[0] == ["' =Header", "Normal"]
    assert parsed[1] == ["' =CMD()", "'\t=1+1"]
    assert parsed[2] == ["'\n+2+2", "'  -3+3"]
    assert parsed[3] == ["' @SUM(A1)", "'\rplain"]

    await create_test_risk(db_session, department_id=test_department.id, owner_id=test_user.id, risk_id_code="R-HDR")
    await db_session.commit()

    for path in (
        "/api/v1/reports/risks/export?format=csv",
        "/api/v1/risks/export",
        "/api/v1/kris/export",
        "/api/v1/vendors/export",
    ):
        resp = await auth_client.get(path)
        assert resp.status_code == 200, (path, resp.text)
        assert resp.headers.get("cache-control") == "no-cache, no-store, must-revalidate"
        assert resp.headers.get("pragma") == "no-cache"


@pytest.mark.asyncio
async def test_high3_historical_replay_breach_created_at_counts_dept_prefilter_and_cross_ownership(
    auth_client: AsyncClient,
    client_factory,
    db_session: AsyncSession,
    test_department: Department,
    test_user: User,
    test_user_employee: User,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.services import report_export_limits

    second_department = Department(name="Second Dept 4C", code="DEPT-4C-2")
    db_session.add(second_department)
    await db_session.flush()

    pre_cutoff = datetime.now(UTC) - timedelta(days=10)
    as_of = (datetime.now(UTC) - timedelta(days=2)).date()

    # 1) Created after cutoff without CREATE log -> excluded.
    await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user.id,
        risk_id_code="R-NO-LOG-NEW",
        overrides={"name": "Post-Cutoff No Log Risk", "created_at": datetime.now(UTC)},
    )

    # 2) Historical risk with 1 pre-cutoff + 1 post-cutoff control link and KRI.
    hist_risk = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user.id,
        risk_id_code="R-COUNTS",
        overrides={"name": "Historical Counts Risk", "created_at": pre_cutoff},
    )
    old_ctrl = await create_test_control(
        db_session, department_id=test_department.id, owner_id=test_user.id, overrides={"created_at": pre_cutoff}
    )
    new_ctrl = await create_test_control(
        db_session, department_id=test_department.id, owner_id=test_user.id, overrides={"created_at": datetime.now(UTC)}
    )
    db_session.add_all(
        [
            ControlRiskLink(control_id=old_ctrl.id, risk_id=hist_risk.id, created_at=pre_cutoff),
            ControlRiskLink(control_id=new_ctrl.id, risk_id=hist_risk.id, created_at=datetime.now(UTC)),
        ]
    )
    future_breach_kri = await create_test_kri(
        db_session,
        risk_id=hist_risk.id,
        metric_name="Future-Only Breach KRI",
        overrides={
            "current_value": 99.0,
            "lower_limit": 0.0,
            "upper_limit": 50.0,
            "last_period_end": as_of + timedelta(days=1),
            "created_at": pre_cutoff,
        },
    )
    db_session.add(
        KRIValueHistory(
            kri_id=future_breach_kri.id,
            value=99.0,
            lower_limit=0.0,
            upper_limit=50.0,
            unit="%",
            breach_status="above",
            period_start=as_of,
            period_end=as_of + timedelta(days=1),
            recorded_at=datetime.now(UTC),
        )
    )
    await create_test_kri(
        db_session,
        risk_id=hist_risk.id,
        metric_name="Post-Cutoff KRI",
        overrides={"created_at": datetime.now(UTC)},
    )
    await db_session.commit()

    risk_resp = await auth_client.get(
        "/api/v1/reports/risks/export",
        params={"format": "csv", "as_of_date": as_of.isoformat()},
    )
    assert risk_resp.status_code == 200, risk_resp.text
    risk_rows = {r["Risk ID"]: r for r in _parse_csv(risk_resp.text)}
    assert "R-NO-LOG-NEW" not in risk_rows
    assert risk_rows["R-COUNTS"]["Controls"] == "1"
    assert risk_rows["R-COUNTS"]["KRIs"] == "1"

    kri_resp = await auth_client.get(
        "/api/v1/reports/kris/export",
        params={"format": "csv", "as_of_date": as_of.isoformat()},
    )
    assert kri_resp.status_code == 200, kri_resp.text
    kri_rows = {r["Metric"]: r for r in _parse_csv(kri_resp.text)}
    assert kri_rows["Future-Only Breach KRI"]["Breach"] == ""

    # 3) Cross-owned post-cutoff ownership gain must not leak historically foreign risk.
    test_user_employee.access_scope = AccessScope.DEPARTMENT
    foreign_risk = await create_test_risk(
        db_session,
        department_id=second_department.id,
        owner_id=test_user.id,
        risk_id_code="R-FOREIGN-GAIN",
        overrides={"name": "Foreign Gain Risk", "created_at": pre_cutoff},
    )
    foreign_kri = await create_test_kri(
        db_session,
        risk_id=foreign_risk.id,
        metric_name="Foreign Gain KRI",
        overrides={"reporting_owner_id": test_user_employee.id, "created_at": pre_cutoff},
    )
    db_session.add(
        ActivityLog(
            entity_type=ActivityEntityType.KRI.value,
            entity_id=foreign_kri.id,
            entity_name=foreign_kri.metric_name,
            action=ActivityAction.UPDATE.value,
            actor_id=test_user.id,
            actor_name=test_user.name,
            department_id=second_department.id,
            changes={"reporting_owner_id": {"old": test_user.id, "new": test_user_employee.id}},
            description="Assigned employee after cutoff",
            created_at=datetime.now(UTC),
        )
    )
    await db_session.commit()

    async with client_factory(current_user=test_user_employee) as emp_client:
        curr = await emp_client.get("/api/v1/reports/risks/export", params={"format": "csv"})
        hist = await emp_client.get(
            "/api/v1/reports/risks/export",
            params={"format": "csv", "as_of_date": as_of.isoformat()},
        )
    assert "R-FOREIGN-GAIN" in {r["Risk ID"] for r in _parse_csv(curr.text)}
    assert "R-FOREIGN-GAIN" not in {r["Risk ID"] for r in _parse_csv(hist.text)}

    # 4) Targeted department pre-filter avoids 413 when unrelated dept exceeds MAX_SYNC_EXPORT_ROWS.
    moved_risk = await create_test_risk(
        db_session,
        department_id=second_department.id,
        owner_id=test_user.id,
        risk_id_code="R-MOVED-OUT",
        overrides={"created_at": pre_cutoff},
    )
    db_session.add(
        ActivityLog(
            entity_type=ActivityEntityType.RISK.value,
            entity_id=moved_risk.id,
            entity_name=moved_risk.name,
            action=ActivityAction.UPDATE.value,
            actor_id=test_user.id,
            actor_name=test_user.name,
            department_id=second_department.id,
            changes={"department_id": {"old": test_department.id, "new": second_department.id}},
            description="Moved out of test_department",
            created_at=datetime.now(UTC),
        )
    )
    for idx in range(6):
        await create_test_risk(
            db_session,
            department_id=second_department.id,
            owner_id=test_user.id,
            risk_id_code=f"R-BULK-{idx}",
            overrides={"created_at": pre_cutoff},
        )
    await db_session.commit()

    monkeypatch.setattr(report_export_limits, "MAX_SYNC_EXPORT_ROWS", 5)
    dept_resp = await auth_client.get(
        "/api/v1/reports/risks/export",
        params={"format": "csv", "department_id": test_department.id, "as_of_date": as_of.isoformat()},
    )
    assert dept_resp.status_code == 200, dept_resp.text
    dept_codes = {r["Risk ID"] for r in _parse_csv(dept_resp.text)}
    assert {"R-COUNTS", "R-MOVED-OUT"}.issubset(dept_codes)


@pytest.mark.asyncio
async def test_high4_quarterly_comparison_and_snapshot_metrics_accuracy(
    db_session: AsyncSession,
    test_department: Department,
    test_user: User,
    monkeypatch: pytest.MonkeyPatch,
):
    second_department = Department(name="Second Dept Snap", code="DEPT-4C-SNAP")
    db_session.add(second_department)
    await db_session.flush()

    q1_start = datetime(2026, 1, 1, tzinfo=UTC)
    q1_end = datetime(2026, 4, 1, tzinfo=UTC)

    # Risk created in Q1 and archived in Q1, later touched in Q2.
    archived_q1 = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user.id,
        risk_id_code="R-Q1-ARCH",
        overrides={
            "created_at": datetime(2026, 2, 10, tzinfo=UTC),
            "is_archived": True,
            "archived_at": datetime(2026, 3, 15, tzinfo=UTC),
            "updated_at": datetime(2026, 5, 1, tzinfo=UTC),
        },
    )
    # Control created AFTER Q1 end must not count as unaudited in Q1.
    await create_test_control(
        db_session,
        department_id=test_department.id,
        owner_id=test_user.id,
        overrides={"created_at": datetime(2026, 5, 1, tzinfo=UTC)},
    )
    # Active risk with ONLY an archived KRI and ONLY an archived Control.
    live_risk = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user.id,
        risk_id_code="R-SNAPSHOT-LIVE",
        overrides={"created_at": datetime(2026, 2, 1, tzinfo=UTC)},
    )
    await create_test_kri(
        db_session,
        risk_id=live_risk.id,
        metric_name="Archived Only KRI",
        overrides={"is_archived": True},
    )
    inactive_ctrl = await create_test_control(
        db_session,
        department_id=test_department.id,
        owner_id=test_user.id,
        overrides={"status": ControlStatus.inactive.value, "is_archived": True, "created_at": q1_start},
    )
    db_session.add(ControlRiskLink(control_id=inactive_ctrl.id, risk_id=live_risk.id))

    vendor = await create_test_vendor(db_session, department_id=test_department.id, owner_id=test_user.id)
    other_vendor = await create_test_vendor(db_session, department_id=second_department.id, owner_id=test_user.id)
    db_session.add_all(
        [
            ApprovalRequest(
                resource_type=ApprovalResourceType.VENDOR,
                resource_id=vendor.id,
                resource_name=vendor.name,
                action_type=ApprovalActionType.EDIT,
                status=ApprovalStatus.PENDING_PRIVILEGED,
                requested_by_id=test_user.id,
                reason="Test privileged approval",
            ),
            ApprovalRequest(
                resource_type=ApprovalResourceType.VENDOR,
                resource_id=other_vendor.id,
                resource_name=other_vendor.name,
                action_type=ApprovalActionType.EDIT,
                status=ApprovalStatus.PENDING,
                requested_by_id=test_user.id,
                reason="Test standard approval",
            ),
        ]
    )
    await db_session.commit()

    q1_metrics = await get_quarter_period_metrics(db_session, q1_start, q1_end, [test_department.id])
    assert q1_metrics["new_risks"] == 2
    assert q1_metrics["archived_risks"] == 1
    assert q1_metrics["unaudited_controls"] == 0
    assert await count_risks_without_kri(db_session, [test_department.id]) == 1
    assert await calculate_control_coverage(db_session, [test_department.id]) == 0.0
    assert await count_pending_approvals(db_session, [test_department.id]) == 1
    assert await count_pending_approvals(db_session, None) == 2

    # Shared snapshot clock across midnight quarter boundary.
    from app.models.quarterly_metric_snapshot import QuarterlyMetricSnapshot

    timestamps = iter([datetime(2026, 3, 31, 23, 59, 59, tzinfo=UTC), datetime(2026, 4, 1, 0, 0, 1, tzinfo=UTC)])
    monkeypatch.setattr("app.core.snapshot_service.utc_now", lambda: next(timestamps, datetime(2026, 4, 1, tzinfo=UTC)))
    global_snap = await capture_current_quarter_snapshots_for_committee(db_session)
    assert global_snap.quarter == "2026-Q1"
    persisted = (await db_session.execute(select(QuarterlyMetricSnapshot))).scalars().all()
    assert len(persisted) >= 2
    assert {snap.quarter for snap in persisted} == {"2026-Q1"}
    assert archived_q1.id is not None


@pytest.mark.asyncio
async def test_high5_log_config_update_writes_audit_log(
    auth_client: AsyncClient,
    db_session: AsyncSession,
):
    response = await auth_client.post(
        "/api/v1/admin/logs/config",
        json={
            "app_log_rotation_size_mb": 25,
            "app_log_retention_count": 10,
            "audit_log_rotation_size_mb": 50,
            "audit_log_retention_count": 30,
        },
    )
    assert response.status_code == 200, response.text
    logs = (
        (
            await db_session.execute(
                select(ActivityLog)
                .where(
                    ActivityLog.entity_type == ActivityEntityType.CONFIG.value,
                    ActivityLog.action == ActivityAction.UPDATE.value,
                )
                .order_by(ActivityLog.id.desc())
            )
        )
        .scalars()
        .all()
    )
    log = next((item for item in logs if item.changes and "app_log_rotation_size_mb" in item.changes), None)
    assert log is not None
    assert log.changes["app_log_rotation_size_mb"]["new"] == 25
    assert log.changes["audit_log_retention_count"]["new"] == 30


@pytest.mark.asyncio
async def test_medium_vendor_reports_and_roi_readiness_b0302(
    db_session: AsyncSession,
    test_department: Department,
    test_user: User,
):
    await create_test_vendor(
        db_session,
        department_id=test_department.id,
        owner_id=test_user.id,
        name="DORA 2025 Vendor",
        overrides={"dora_relevant": True, "created_at": datetime(2025, 6, 1, tzinfo=UTC)},
    )
    await create_test_vendor(
        db_session,
        department_id=test_department.id,
        owner_id=test_user.id,
        name="Non-DORA 2026 Vendor",
        overrides={"dora_relevant": False, "created_at": datetime(2026, 2, 1, tzinfo=UTC)},
    )
    await db_session.commit()

    dora_reg = await VendorReportingService.build_dora_register(db_session, current_user=test_user)
    assert [row.name for row in dora_reg] == ["DORA 2025 Vendor"]
    annual_2025 = await VendorReportingService.build_annual_report(db_session, current_user=test_user, year=2025)
    assert [row.name for row in annual_2025.vendors] == ["DORA 2025 Vendor"]
    assert _safe_replaceability_regulatory_value("legacy_unknown_val") == ""

    # RoI readiness B_03.02 enforces _provider_identifier_pair_is_ready (not mere non-empty strings).
    params = IctWorkbookParameterSet(
        version="1.0",
        values={**{p.name: p.default for p in ICT_WORKBOOK_PARAMETERS}, "P_LEI": "000000DEMO0000000154"},
    )
    graph = IctRegisterGraph(
        vendors=(
            VendorDerivationInput(
                id=1,
                name="Bad Identifier Pair Vendor",
                country="CZ",
                person_type="Právnická osoba",
                identifier_type="INVALID_ID_TYPE",
                identifier_value="12345",
            ),
        ),
        contracts=(
            VendorContractInput(
                id=10,
                vendor_id=1,
                contract_reference="CTR-1",
                roi_scope="Ano",
            ),
        ),
    )
    readiness = derive_roi_readiness(
        graph,
        RoiRegisterSupplement(),
        derive_ict_register(graph, params),
        params,
    )
    b0302 = next(t for t in readiness.templates if t.code == "B_03.02")
    assert b0302.row_count == 1
    assert b0302.gap_row_count == 1
    missing_keys = {m.key for m in b0302.gap_rows[0].missing}
    assert "provider_identification_code" in missing_keys
    assert "provider_identification_type" in missing_keys


@pytest.mark.asyncio
async def test_medium_activity_log_enum_422_ilike_escape_and_date_to_floor(
    client_cro: AsyncClient,
    db_session: AsyncSession,
    test_department: Department,
    test_user: User,
):
    db_session.add_all(
        [
            ActivityLog(
                entity_type=ActivityEntityType.RISK.value,
                entity_id=1,
                entity_name="100%_literal",
                action=ActivityAction.CREATE.value,
                actor_id=test_user.id,
                actor_name=test_user.name,
                department_id=test_department.id,
                description="Literal match 100%_literal",
                created_at=datetime.now(UTC) - timedelta(days=2),
            ),
            ActivityLog(
                entity_type=ActivityEntityType.RISK.value,
                entity_id=2,
                entity_name="100XYZliteral",
                action=ActivityAction.CREATE.value,
                actor_id=test_user.id,
                actor_name=test_user.name,
                department_id=test_department.id,
                description="Wildcard decoy 100XYZliteral",
                created_at=datetime.now(UTC) - timedelta(days=2),
            ),
            ActivityLog(
                entity_type=ActivityEntityType.RISK.value,
                entity_id=3,
                entity_name="Ancient Risk",
                action=ActivityAction.CREATE.value,
                actor_id=test_user.id,
                actor_name=test_user.name,
                department_id=test_department.id,
                description="Too old for 90-day window",
                created_at=datetime(2025, 1, 1, tzinfo=UTC),
            ),
        ]
    )
    await db_session.commit()

    assert (await client_cro.get("/api/v1/activity-log", params={"entity_type": "invalid_entity"})).status_code == 422
    assert (await client_cro.get("/api/v1/activity-log", params={"action": "invalid_action"})).status_code == 422

    escaped_resp = await client_cro.get("/api/v1/activity-log", params={"search": "100%_"})
    assert escaped_resp.status_code == 200
    descs = [item["description"] for item in escaped_resp.json()["items"]]
    assert "Literal match 100%_literal" in descs
    assert "Wildcard decoy 100XYZliteral" not in descs

    bounded_resp = await client_cro.get(
        "/api/v1/activity-log",
        params={"search": "Ancient", "date_to": datetime(2025, 12, 1, tzinfo=UTC).isoformat()},
    )
    assert bounded_resp.status_code == 200
    assert all(item["entity_name"] != "Ancient Risk" for item in bounded_resp.json()["items"])

    explicit_resp = await client_cro.get(
        "/api/v1/activity-log",
        params={
            "search": "Ancient",
            "date_from": datetime(2024, 12, 1, tzinfo=UTC).isoformat(),
            "date_to": datetime(2025, 12, 1, tzinfo=UTC).isoformat(),
        },
    )
    assert explicit_resp.status_code == 200
    assert any(item["entity_name"] == "Ancient Risk" for item in explicit_resp.json()["items"])

    assert (await client_cro.get("/api/v1/go-to/records", params={"q": "x" * 201})).status_code == 422


@pytest.mark.asyncio
async def test_medium_committee_recent_activity_requires_activity_log_read_permission(
    client: AsyncClient,
    db_session: AsyncSession,
    test_department: Department,
    test_user: User,
):
    db_session.add(
        ActivityLog(
            entity_type=ActivityEntityType.RISK.value,
            entity_id=99,
            entity_name="RISK-99",
            action=ActivityAction.CREATE.value,
            actor_id=test_user.id,
            actor_name=test_user.name,
            department_id=test_department.id,
            description="Sensitive activity",
            created_at=datetime.now(UTC) - timedelta(days=1),
        )
    )
    role = Role(name="risk_only_committee", display_name="Risk Only", description="No activity_log:read")
    db_session.add(role)
    await db_session.flush()
    perm = (
        await db_session.execute(select(Permission).where(Permission.resource == "risks", Permission.action == "read"))
    ).scalar_one_or_none()
    if perm is None:
        perm = Permission(resource="risks", action="read", description="Read risks")
        db_session.add(perm)
        await db_session.flush()
    db_session.add(RolePermission(role_id=role.id, permission_id=perm.id))
    no_audit_user = User(
        name="No Audit Committee User",
        email="no.audit.committee@example.com",
        role_id=role.id,
        department_id=test_department.id,
        is_active=True,
        access_scope=AccessScope.GLOBAL,
    )
    db_session.add(no_audit_user)
    await db_session.commit()

    comm_resp = await client.get(
        "/api/v1/dashboard/committee-summary",
        headers={"X-Mock-User-Id": str(no_audit_user.id)},
    )
    assert comm_resp.status_code == 200
    assert comm_resp.json()["recent_activity"] == []


@pytest.mark.asyncio
async def test_low_structured_logs_lines_bounds_and_tail_estimate(
    auth_client: AsyncClient,
    tmp_path: Path,
):
    assert (await auth_client.get("/api/v1/admin/logs/recent", params={"lines": 0})).status_code == 422
    assert (await auth_client.get("/api/v1/admin/logs/recent", params={"lines": 501})).status_code == 422
    assert (await auth_client.get("/api/v1/admin/logs/audit", params={"lines": 1001})).status_code == 422

    small_log = tmp_path / "small.log"
    small_log.write_text('{"msg": "a"}\n{"msg": "b"}\n{"msg": "c"}\n', encoding="utf-8")
    tail_small, est_small = tail_log_file_runtime(small_log, 2)
    assert len(tail_small) == 2
    assert est_small == 3

    big_log = tmp_path / "big.log"
    line_payload = '{"msg": "' + ("x" * 100) + '"}\n'
    big_log.write_text(line_payload * 500, encoding="utf-8")
    tail_big, est_big = tail_log_file_runtime(big_log, 5)
    assert len(tail_big) == 5
    # With accurate bytes_read estimation (not file_size/len(lines)), estimate is ~500, not ~5!
    assert 400 <= est_big <= 600


@pytest.mark.asyncio
async def test_r1c_export_snapshot_redacted_fields_and_kri_history_as_of_cleanup(
    db_session: AsyncSession,
    test_department: Department,
    test_user: User,
):
    from datetime import date

    from app.services._reporting.exports.fetch import _apply_kri_history_as_of
    from app.services.export_snapshot_service import ExportSnapshotService

    now = datetime.now(UTC)
    as_of = (now - timedelta(days=2)).date()
    pre_cutoff = now - timedelta(days=10)

    risk = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user.id,
        risk_id_code="R-R1C-26",
        overrides={"created_at": pre_cutoff},
    )
    kri_unreverted = await create_test_kri(
        db_session,
        risk_id=risk.id,
        metric_name="R1C Future Unreverted",
        overrides={"current_value": 99.0, "lower_limit": 0.0, "upper_limit": 50.0, "created_at": pre_cutoff},
    )
    kri_reverted = await create_test_kri(
        db_session,
        risk_id=risk.id,
        metric_name="R1C Future Reverted",
        overrides={"current_value": 99.0, "lower_limit": 0.0, "upper_limit": 50.0, "created_at": pre_cutoff},
    )
    kri_no_history = await create_test_kri(
        db_session,
        risk_id=risk.id,
        metric_name="R1C No History Redacted Reported",
        overrides={"current_value": 20.0, "lower_limit": 0.0, "upper_limit": 50.0, "created_at": pre_cutoff},
    )
    db_session.add_all(
        [
            KRIValueHistory(
                kri_id=kri_unreverted.id,
                value=99.0,
                lower_limit=0.0,
                upper_limit=50.0,
                unit="%",
                breach_status="above",
                period_start=as_of,
                period_end=as_of + timedelta(days=1),
                recorded_at=now,
            ),
            KRIValueHistory(
                kri_id=kri_reverted.id,
                value=99.0,
                lower_limit=0.0,
                upper_limit=50.0,
                unit="%",
                breach_status="above",
                period_start=as_of,
                period_end=as_of + timedelta(days=1),
                recorded_at=now,
            ),
            ActivityLog(
                entity_type=ActivityEntityType.KRI.value,
                entity_id=kri_no_history.id,
                entity_name=kri_no_history.metric_name,
                action=ActivityAction.UPDATE.value,
                actor_id=test_user.id,
                actor_name=test_user.name,
                department_id=test_department.id,
                changes={
                    "is_archived": {"old": REDACTED_VALUE, "new": False},
                    "last_reported_at": {"old": REDACTED_VALUE, "new": now.isoformat()},
                },
                description="Redacted KRI audit update",
                created_at=now,
            ),
        ]
    )
    await db_session.commit()

    # R1C #2: last_reported_at and is_archived map "[REDACTED]" -> None in ExportSnapshotService.
    replayed = await ExportSnapshotService.apply_as_of_snapshot(
        db_session,
        rows=[
            {
                "id": kri_no_history.id,
                "is_archived": False,
                "last_reported_at": now,
                "created_at": pre_cutoff,
            }
        ],
        entity_type=ActivityEntityType.KRI,
        as_of_date=as_of,
    )
    assert replayed[0]["is_archived"] is None
    assert replayed[0]["last_reported_at"] is None

    # R1C #6: _apply_kri_history_as_of clears redacted/future last_reported_at even when last_period_end is None,
    # parses ISO string last_period_end > as_of_date, and clears un-reverted future current_value while
    # preserving already-reverted pre-cutoff values.
    rows = [
        {
            "id": kri_unreverted.id,
            "current_value": 99.0,
            "lower_limit": 0.0,
            "upper_limit": 50.0,
            "breach_status": "above",
            "last_period_end": (as_of + timedelta(days=1)).isoformat(),
            "last_reported_at": now.isoformat(),
        },
        {
            "id": kri_reverted.id,
            "current_value": 25.0,
            "lower_limit": 0.0,
            "upper_limit": 50.0,
            "breach_status": "above",
            "last_period_end": None,
            "last_reported_at": REDACTED_VALUE,
        },
        {
            "id": kri_no_history.id,
            "current_value": 20.0,
            "lower_limit": 0.0,
            "upper_limit": 50.0,
            "breach_status": "above",
            "last_period_end": None,
            "last_reported_at": now,
        },
    ]
    cleaned = {row["id"]: row for row in await _apply_kri_history_as_of(db_session, rows, as_of)}
    assert cleaned[kri_unreverted.id]["last_period_end"] is None
    assert cleaned[kri_unreverted.id]["last_reported_at"] is None
    assert cleaned[kri_unreverted.id]["current_value"] is None
    assert cleaned[kri_unreverted.id]["breach_status"] is None

    assert cleaned[kri_reverted.id]["last_reported_at"] is None
    assert cleaned[kri_reverted.id]["current_value"] == 25.0
    assert cleaned[kri_reverted.id]["breach_status"] is None

    assert cleaned[kri_no_history.id]["last_reported_at"] is None
    assert cleaned[kri_no_history.id]["breach_status"] == "within"
    assert isinstance(as_of, date)


@pytest.mark.asyncio
async def test_r1c_siem_redacts_replacement_primary_process(
    db_session: AsyncSession,
    test_department: Department,
    test_user: User,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.core import activity_logger

    emitted: list[dict[str, object]] = []

    def _capture_info(_event: str, **kwargs: object) -> None:
        emitted.append(kwargs)

    monkeypatch.setattr(activity_logger.audit_logger, "info", _capture_info)

    await activity_logger.log_activity(
        db_session,
        entity_type=ActivityEntityType.ASSET_LINK,
        entity_id=123,
        entity_name="Asset Link",
        action=ActivityAction.UPDATE,
        actor=test_user,
        department_id=test_department.id,
        changes={
            "is_primary": {"old": True, "new": False},
            "relationship_target": {"old": None, "new": "Secret Vendor"},
            "replacement_primary_process": {"old": None, "new": "Core Payments Settlement"},
        },
        description="Demoted primary process link",
    )

    assert len(emitted) == 1
    siem_changes = emitted[0]["changes"]
    assert isinstance(siem_changes, dict)
    assert siem_changes["relationship_target"] == "[REDACTED]"
    assert siem_changes["replacement_primary_process"] == "[REDACTED]"
    assert siem_changes["is_primary"] == {"old": True, "new": False}


@pytest.mark.asyncio
async def test_r1c_narrowed_historical_activity_scans_ignore_unrelated_logs(
    db_session: AsyncSession,
    test_department: Department,
    test_user: User,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.services._reporting.exports import fetch as export_fetch
    from app.services._reporting.exports import filters as export_filters

    second_department = Department(name="Second Dept R1C Scan", code="DEPT-R1C-SCAN")
    db_session.add(second_department)
    await db_session.flush()

    now = datetime.now(UTC)
    as_of = (now - timedelta(days=2)).date()
    pre_cutoff = now - timedelta(days=10)

    risk_a = await create_test_risk(
        db_session,
        department_id=test_department.id,
        owner_id=test_user.id,
        risk_id_code="R-R1C-SCAN-A",
        overrides={"created_at": pre_cutoff},
    )
    risk_b = await create_test_risk(
        db_session,
        department_id=second_department.id,
        owner_id=test_user.id,
        risk_id_code="R-R1C-SCAN-B",
        overrides={"created_at": pre_cutoff},
    )
    reassigned_kri = await create_test_kri(
        db_session,
        risk_id=risk_b.id,
        metric_name="R1C Reassigned KRI",
        overrides={"created_at": pre_cutoff},
    )
    # 10 unrelated post-cutoff logs exceeding patched MAX_SYNC_EXPORT_RELATED_ROWS=5
    for idx in range(10):
        db_session.add(
            ActivityLog(
                entity_type=ActivityEntityType.RISK.value,
                entity_id=risk_b.id,
                entity_name=risk_b.name,
                action=ActivityAction.UPDATE.value if idx % 2 == 0 else ActivityAction.CREATE.value,
                actor_id=test_user.id,
                actor_name=test_user.name,
                department_id=second_department.id,
                changes={"name": {"old": f"old-{idx}", "new": f"new-{idx}"}},
                description="Unrelated risk update",
                created_at=now,
            )
        )
        db_session.add(
            ActivityLog(
                entity_type=ActivityEntityType.KRI.value,
                entity_id=reassigned_kri.id + 1000 + idx,
                entity_name=f"Noise KRI {idx}",
                action=ActivityAction.UPDATE.value if idx % 2 == 0 else ActivityAction.DELETE.value,
                actor_id=test_user.id,
                actor_name=test_user.name,
                department_id=second_department.id,
                changes={"current_value": {"old": float(idx), "new": float(idx + 1)}},
                description="Unrelated KRI update",
                created_at=now,
            )
        )
    # One relevant department move and one relevant KRI risk reassignment
    db_session.add_all(
        [
            ActivityLog(
                entity_type=ActivityEntityType.RISK.value,
                entity_id=risk_b.id,
                entity_name=risk_b.name,
                action=ActivityAction.UPDATE.value,
                actor_id=test_user.id,
                actor_name=test_user.name,
                department_id=second_department.id,
                changes={"department_id": {"old": test_department.id, "new": second_department.id}},
                description="Moved out of test_department",
                created_at=now,
            ),
            ActivityLog(
                entity_type=ActivityEntityType.KRI.value,
                entity_id=reassigned_kri.id,
                entity_name=reassigned_kri.metric_name,
                action=ActivityAction.UPDATE.value,
                actor_id=test_user.id,
                actor_name=test_user.name,
                department_id=second_department.id,
                changes={"risk_id": {"old": risk_a.id, "new": risk_b.id}},
                description="Reassigned KRI from risk_a to risk_b",
                created_at=now,
            ),
        ]
    )
    await db_session.commit()

    monkeypatch.setattr(export_filters, "MAX_SYNC_EXPORT_RELATED_ROWS", 5)
    monkeypatch.setattr(export_fetch, "MAX_SYNC_EXPORT_RELATED_ROWS", 5)

    dept_candidates = await export_filters._historical_department_candidate_ids(
        db_session,
        entity_type=ActivityEntityType.RISK,
        department_id=test_department.id,
        as_of_date=as_of,
    )
    assert dept_candidates == {risk_b.id}

    reassigned_ids = await export_filters._historical_reassigned_kri_ids(db_session, as_of_date=as_of)
    assert reassigned_ids == {reassigned_kri.id}

    risk_rows = [{"id": risk_a.id, "control_count": 0, "kri_count": 0}]
    recomputed = await export_fetch._recompute_risk_counts_as_of(db_session, risk_rows, as_of)
    assert recomputed[0]["kri_count"] == 1


@pytest.mark.asyncio
async def test_r1c_scoped_pending_approvals_attributes_create_proposals_to_target_department(
    db_session: AsyncSession,
    test_department: Department,
    test_user_cro: User,
    test_user_employee: User,
):
    from app.models import GovernedMutationProposal

    second_department = Department(name="Second Dept R1C Snap", code="DEPT-R1C-SNAP")
    db_session.add(second_department)
    await db_session.flush()

    # Global CRO with no department_id proposes PROCESS/ASSET/VENDOR creations targeting second_department
    test_user_cro.department_id = None
    await db_session.flush()

    specs = [
        (ApprovalResourceType.PROCESS, "process.create", "process", "owning_department_id"),
        (ApprovalResourceType.ASSET, "asset.create", "asset", "owning_department_id"),
        (ApprovalResourceType.VENDOR, "vendor.create", "vendor", "department_id"),
    ]
    for idx, (res_type, kind, primary_type, dept_field) in enumerate(specs):
        req = ApprovalRequest(
            resource_type=res_type,
            resource_id=None,
            resource_name=f"Proposed {primary_type} {idx}",
            action_type=ApprovalActionType.CREATE,
            status=ApprovalStatus.PENDING,
            requested_by_id=test_user_cro.id,
            pending_changes={"name": {"old": None, "new": f"Proposed {primary_type} {idx}"}},
            reason="R1C target department attribution",
        )
        db_session.add(req)
        await db_session.flush()
        db_session.add(
            GovernedMutationProposal(
                proposal_id=f"r1c-prop-{idx}",
                proposal_version=1,
                schema_version=1,
                approval_request_id=req.id,
                mutation_kind=kind,
                primary_resource_type=primary_type,
                primary_resource_id=None,
                primary_resource_name=req.resource_name,
                scenario_snapshot={"key": "test", "requires_approval": True, "approver_roles": ["cro"]},
                base_versions={},
                before_snapshot={},
                after_snapshot={"name": req.resource_name},
                derived_impact_snapshot={},
                proposed_changes={"after": {dept_field: second_department.id, "name": req.resource_name}},
                impacted_resources_snapshot=[],
                requested_by_id=test_user_cro.id,
            )
        )

    # Fallback: legacy/payloadless CREATE proposal without target department attributes to requester.department_id
    fallback_req = ApprovalRequest(
        resource_type=ApprovalResourceType.VENDOR,
        resource_id=None,
        resource_name="Fallback Vendor Create",
        action_type=ApprovalActionType.CREATE,
        status=ApprovalStatus.PENDING,
        requested_by_id=test_user_employee.id,
        pending_changes={"name": {"old": None, "new": "Fallback Vendor Create"}},
        reason="Fallback to requester department",
    )
    db_session.add(fallback_req)
    await db_session.commit()

    assert await count_pending_approvals(db_session, [second_department.id]) == 3
    assert await count_pending_approvals(db_session, [test_department.id]) == 1

