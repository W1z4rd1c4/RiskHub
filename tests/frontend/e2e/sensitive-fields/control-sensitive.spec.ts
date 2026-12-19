/**
 * E2E Tests for Control Sensitive Field Changes
 * Tests BUSINESS_LOGIC.md §6.1 - Control Sensitive Fields.
 *
 * These specs assert deterministic approval fixtures seeded by
 * `backend/scripts/seed_e2e_sensitive_approvals.py` plus live edit access.
 */
import { expect, test } from '../fixtures/auth.fixture';
import { E2E_CONTROLS, E2E_SENSITIVE_APPROVALS } from '../fixtures/e2e-data';
import { ApprovalsPage } from '../pages/ApprovalsPage';
import { ControlsPage } from '../pages/ControlsPage';
import { expectSensitiveApproval } from './sensitiveApprovalAssertions';

test.describe('Control Sensitive Field Changes (§6.1)', () => {
    test('Pending control_owner_id change shows old/new owner diff with approver vs requester actions', async ({ riskManagerPage, deptHeadPage }) => {
        await expectSensitiveApproval(riskManagerPage, E2E_SENSITIVE_APPROVALS.CONTROL_OWNER_CHANGE);

        const rmApprovals = new ApprovalsPage(riskManagerPage);
        const rmIndex = await rmApprovals.findCardByReason(E2E_SENSITIVE_APPROVALS.CONTROL_OWNER_CHANGE.reason);
        expect(rmIndex).toBeGreaterThanOrEqual(0);
        expect(await rmApprovals.isApproveButtonVisible(rmIndex)).toBe(true);
        expect(await rmApprovals.isRejectButtonVisible(rmIndex)).toBe(true);

        const requesterApprovals = new ApprovalsPage(deptHeadPage);
        await requesterApprovals.navigate();
        await requesterApprovals.selectMyRequests();
        const requesterIndex = await requesterApprovals.findCardByReason(E2E_SENSITIVE_APPROVALS.CONTROL_OWNER_CHANGE.reason);
        expect(requesterIndex).toBeGreaterThanOrEqual(0);
        expect(await requesterApprovals.isApproveButtonVisible(requesterIndex)).toBe(false);
        expect(await requesterApprovals.isCancelButtonVisible(requesterIndex)).toBe(true);
    });

    test('Pending control department_id change shows old/new department diff and allows resolution', async ({ riskManagerPage }) => {
        await expectSensitiveApproval(riskManagerPage, E2E_SENSITIVE_APPROVALS.CONTROL_DEPARTMENT_CHANGE);

        const approvalsPage = new ApprovalsPage(riskManagerPage);
        const index = await approvalsPage.findCardByReason(E2E_SENSITIVE_APPROVALS.CONTROL_DEPARTMENT_CHANGE.reason);
        expect(index).toBeGreaterThanOrEqual(0);
        expect(await approvalsPage.isApproveButtonVisible(index)).toBe(true);
        expect(await approvalsPage.isRejectButtonVisible(index)).toBe(true);
    });

    test('Privileged CRO can open control detail with direct Edit access', async ({ croPage }) => {
        const controlsPage = new ControlsPage(croPage);
        await controlsPage.navigate();
        await controlsPage.search(E2E_CONTROLS.ARCHIVE_ACTIVE_PAIR.name);
        await controlsPage.openRowByText(E2E_CONTROLS.ARCHIVE_ACTIVE_PAIR.name);

        const editButton = croPage.getByRole('button', { name: /^(Edit control|Upravit kontrolu)$/i });
        await expect(editButton).toBeVisible();
    });
});
