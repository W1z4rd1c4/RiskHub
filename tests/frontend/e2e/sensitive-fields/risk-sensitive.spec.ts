/**
 * E2E Tests for Risk Sensitive Field Changes
 * Tests BUSINESS_LOGIC.md §6.1 and §6.3 - Risk Sensitive Fields.
 *
 * These specs assert deterministic approval fixtures seeded by
 * `backend/scripts/seed_e2e_sensitive_approvals.py`.
 */
import { expect, test } from '../fixtures/auth.fixture';
import { E2E_SENSITIVE_APPROVALS } from '../fixtures/e2e-data';
import { ApprovalsPage } from '../pages/ApprovalsPage';
import { expectSensitiveApproval } from './sensitiveApprovalAssertions';

test.describe('Risk Sensitive Field Changes (§6.1 & §6.3)', () => {
    test('Pending risk owner_id change shows old/new owner diff and requester/approver action split', async ({ riskManagerPage, deptHeadPage }) => {
        await expectSensitiveApproval(riskManagerPage, E2E_SENSITIVE_APPROVALS.RISK_OWNER_CHANGE);

        const rmApprovals = new ApprovalsPage(riskManagerPage);
        const rmIndex = await rmApprovals.findCardByReason(E2E_SENSITIVE_APPROVALS.RISK_OWNER_CHANGE.reason);
        expect(rmIndex).toBeGreaterThanOrEqual(0);
        expect(await rmApprovals.isApproveButtonVisible(rmIndex)).toBe(true);
        expect(await rmApprovals.isRejectButtonVisible(rmIndex)).toBe(true);

        const requesterApprovals = new ApprovalsPage(deptHeadPage);
        await requesterApprovals.navigate();
        await requesterApprovals.selectMyRequests();
        const reqIndex = await requesterApprovals.findCardByReason(E2E_SENSITIVE_APPROVALS.RISK_OWNER_CHANGE.reason);
        expect(reqIndex).toBeGreaterThanOrEqual(0);
        expect(await requesterApprovals.isApproveButtonVisible(reqIndex)).toBe(false);
        expect(await requesterApprovals.isCancelButtonVisible(reqIndex)).toBe(true);
    });

    test('Pending risk department_id change shows old/new department diff and allows resolution', async ({ riskManagerPage }) => {
        await expectSensitiveApproval(riskManagerPage, E2E_SENSITIVE_APPROVALS.RISK_DEPARTMENT_CHANGE);

        const approvalsPage = new ApprovalsPage(riskManagerPage);
        const index = await approvalsPage.findCardByReason(E2E_SENSITIVE_APPROVALS.RISK_DEPARTMENT_CHANGE.reason);
        expect(index).toBeGreaterThanOrEqual(0);
        expect(await approvalsPage.isApproveButtonVisible(index)).toBe(true);
    });

    test('Pending risk category change shows Operational -> Strategic diff', async ({ riskManagerPage }) => {
        await expectSensitiveApproval(riskManagerPage, E2E_SENSITIVE_APPROVALS.RISK_CATEGORY_CHANGE);
    });

    test('Pending is_priority downgrade (true -> false) shows Yes -> No diff and allows CRO resolution', async ({ croPage }) => {
        await expectSensitiveApproval(croPage, E2E_SENSITIVE_APPROVALS.RISK_PRIORITY_DOWNGRADE);

        const approvalsPage = new ApprovalsPage(croPage);
        const index = await approvalsPage.findCardByReason(E2E_SENSITIVE_APPROVALS.RISK_PRIORITY_DOWNGRADE.reason);
        expect(index).toBeGreaterThanOrEqual(0);
        expect(await approvalsPage.isApproveButtonVisible(index)).toBe(true);
        expect(await approvalsPage.isRejectButtonVisible(index)).toBe(true);
    });
});
