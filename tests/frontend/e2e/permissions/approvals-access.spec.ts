/**
 * E2E Tests for Approvals Permissions
 * Tests BUSINESS_LOGIC.md §4 - Permission Matrix for approvals
 *
 * Permission coverage:
 * - approvals:read - All business roles (queue scoped by role/ownership)
 * - approvals:write - Privileged resolvers and designated primary approvers
 * - Self-Approval Prevention & Requester Cancellation
 */
import { test, expect } from '../fixtures/auth.fixture';
import { E2E_APPROVALS } from '../fixtures/e2e-data';
import { ApprovalsPage } from '../pages/ApprovalsPage';

test.describe('Approvals Permissions', () => {
    test.describe('approvals:read - View Approvals', () => {
        test('Risk Manager can access approvals page', async ({ riskManagerPage }) => {
            const approvalsPage = new ApprovalsPage(riskManagerPage);
            await approvalsPage.navigate();
            await approvalsPage.expectPageVisible();
            await approvalsPage.expectCardsLoaded(1);
        });

        test('CRO can access approvals page', async ({ croPage }) => {
            const approvalsPage = new ApprovalsPage(croPage);
            await approvalsPage.navigate();
            await approvalsPage.expectPageVisible();
            await approvalsPage.expectCardsLoaded(1);
        });

        test('Department Head can access approvals page', async ({ deptHeadPage }) => {
            const approvalsPage = new ApprovalsPage(deptHeadPage);
            await approvalsPage.navigate();
            await approvalsPage.expectPageVisible();
            await expect(approvalsPage.pendingQueueTab).toBeVisible();
            await expect(approvalsPage.myRequestsTab).toBeVisible();
        });

        test('Employee can access approvals page and view own requests', async ({ employeePage }) => {
            const approvalsPage = new ApprovalsPage(employeePage);
            await approvalsPage.navigate();
            await approvalsPage.expectPageVisible();
            await approvalsPage.selectMyRequests();

            const index = await approvalsPage.findCardByReason(E2E_APPROVALS.PENDING_RISK_DELETE.reason);
            expect(index, 'Employee should see their seeded pending risk delete request').toBeGreaterThanOrEqual(0);
            await approvalsPage.expectStatus(index, E2E_APPROVALS.PENDING_RISK_DELETE.status);
        });
    });

    test.describe('approvals:write - Approve/Reject/Cancel Action Visibility', () => {
        test('Risk Manager sees Approve, Reject, and Cancel buttons on independent pending request', async ({ riskManagerPage }) => {
            const approvalsPage = new ApprovalsPage(riskManagerPage);
            await approvalsPage.navigate();

            const index = await approvalsPage.findCardByReason(E2E_APPROVALS.PENDING_RISK_DELETE.reason);
            expect(index, `Expected seeded approval: ${E2E_APPROVALS.PENDING_RISK_DELETE.reason}`).toBeGreaterThanOrEqual(0);
            await approvalsPage.expectStatus(index, E2E_APPROVALS.PENDING_RISK_DELETE.status);

            expect(await approvalsPage.isApproveButtonVisible(index)).toBe(true);
            expect(await approvalsPage.isRejectButtonVisible(index)).toBe(true);
            expect(await approvalsPage.isCancelButtonVisible(index)).toBe(true);
        });

        test('CRO sees Approve and Reject buttons on pending privileged request', async ({ croPage }) => {
            const approvalsPage = new ApprovalsPage(croPage);
            await approvalsPage.navigate();

            const index = await approvalsPage.findCardByReason(E2E_APPROVALS.PENDING_PRIVILEGED_EDIT.reason);
            expect(index, `Expected seeded approval: ${E2E_APPROVALS.PENDING_PRIVILEGED_EDIT.reason}`).toBeGreaterThanOrEqual(0);
            await approvalsPage.expectStatus(index, E2E_APPROVALS.PENDING_PRIVILEGED_EDIT.status);

            expect(await approvalsPage.isApproveButtonVisible(index)).toBe(true);
            expect(await approvalsPage.isRejectButtonVisible(index)).toBe(true);
        });

        test('Employee sees Cancel but not Approve/Reject on own pending request', async ({ employeePage }) => {
            const approvalsPage = new ApprovalsPage(employeePage);
            await approvalsPage.navigate();
            await approvalsPage.selectMyRequests();

            const index = await approvalsPage.findCardByReason(E2E_APPROVALS.PENDING_RISK_DELETE.reason);
            expect(index, `Expected own request: ${E2E_APPROVALS.PENDING_RISK_DELETE.reason}`).toBeGreaterThanOrEqual(0);
            await approvalsPage.expectStatus(index, E2E_APPROVALS.PENDING_RISK_DELETE.status);

            expect(await approvalsPage.isApproveButtonVisible(index)).toBe(false);
            expect(await approvalsPage.isRejectButtonVisible(index)).toBe(false);
            expect(await approvalsPage.isCancelButtonVisible(index)).toBe(true);
        });

        test('Department Head sees Approve (not Reject) as primary approver on subordinate request', async ({ deptHeadPage }) => {
            const approvalsPage = new ApprovalsPage(deptHeadPage);
            await approvalsPage.navigate();

            const index = await approvalsPage.findCardByReason(E2E_APPROVALS.PENDING_RISK_DELETE.reason);
            expect(index, 'Ops Dept Head is primary approver for ops.analyst delete request').toBeGreaterThanOrEqual(0);
            await approvalsPage.expectStatus(index, E2E_APPROVALS.PENDING_RISK_DELETE.status);

            expect(await approvalsPage.isApproveButtonVisible(index)).toBe(true);
            expect(await approvalsPage.isRejectButtonVisible(index)).toBe(false);
        });
    });

    test.describe('Self-Approval Prevention', () => {
        test('Department Head cannot approve or reject own escalated request on My Requests', async ({ deptHeadPage }) => {
            const approvalsPage = new ApprovalsPage(deptHeadPage);
            await approvalsPage.navigate();
            await approvalsPage.selectMyRequests();

            const index = await approvalsPage.findCardByReason(E2E_APPROVALS.PENDING_PRIORITY_DELETE.reason);
            expect(index, 'Ops Dept Head should see own escalated priority-risk delete request').toBeGreaterThanOrEqual(0);
            await approvalsPage.expectStatus(index, E2E_APPROVALS.PENDING_PRIORITY_DELETE.status);

            expect(await approvalsPage.isApproveButtonVisible(index)).toBe(false);
            expect(await approvalsPage.isRejectButtonVisible(index)).toBe(false);
            expect(await approvalsPage.isCancelButtonVisible(index)).toBe(true);
        });
    });

    test.describe('Approval Resolution Dialogs', () => {
        test('Privileged user can open Approve and Reject dialogs with notes input without mutating fixture', async ({ riskManagerPage }) => {
            const approvalsPage = new ApprovalsPage(riskManagerPage);
            await approvalsPage.navigate();

            const index = await approvalsPage.findCardByReason(E2E_APPROVALS.PENDING_RISK_DELETE.reason);
            expect(index, `Expected seeded approval: ${E2E_APPROVALS.PENDING_RISK_DELETE.reason}`).toBeGreaterThanOrEqual(0);

            await approvalsPage.clickApprove(index);
            await expect(approvalsPage.resolutionNotesInput).toBeVisible();
            await expect(approvalsPage.dialogApproveButton).toBeVisible();
            await approvalsPage.closeResolutionDialog();
            await expect(approvalsPage.resolutionDialog).toBeHidden();

            await approvalsPage.clickReject(index);
            await expect(approvalsPage.resolutionNotesInput).toBeVisible();
            await expect(approvalsPage.dialogRejectButton).toBeVisible();
            await approvalsPage.closeResolutionDialog();
            await expect(approvalsPage.resolutionDialog).toBeHidden();
        });
    });
});
