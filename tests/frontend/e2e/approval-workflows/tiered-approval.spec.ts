/**
 * E2E Tests for Tiered Approval Model
 * Tests BUSINESS_LOGIC.md §5.2 and §5.3 - Tiered Approval
 *
 * Coverage:
 * - Primary approval routing for non-privileged delete requests
 * - Escalated pending_privileged requests visible and resolvable by CRO and Risk Manager
 * - Control archive approvals rendered with control entity type and approver actions
 */
import { test, expect } from '../fixtures/auth.fixture';
import { E2E_APPROVALS } from '../fixtures/e2e-data';
import { ApprovalsPage } from '../pages/ApprovalsPage';

test.describe('Tiered Approval Model', () => {
    test.describe('§5.2 Primary Approval', () => {
        test('Non-privileged employee delete request awaits primary approval from Department Head', async ({ employeePage, deptHeadPage }) => {
            const employeeApprovals = new ApprovalsPage(employeePage);
            await employeeApprovals.navigate();
            await employeeApprovals.selectMyRequests();

            const employeeIndex = await employeeApprovals.findCardByReason(E2E_APPROVALS.PENDING_RISK_DELETE.reason);
            expect(employeeIndex, 'Employee should see pending risk delete on My Requests').toBeGreaterThanOrEqual(0);
            await employeeApprovals.expectStatus(employeeIndex, E2E_APPROVALS.PENDING_RISK_DELETE.status);
            expect(await employeeApprovals.isApproveButtonVisible(employeeIndex)).toBe(false);
            expect(await employeeApprovals.isCancelButtonVisible(employeeIndex)).toBe(true);

            const deptHeadApprovals = new ApprovalsPage(deptHeadPage);
            await deptHeadApprovals.navigate();

            const approverIndex = await deptHeadApprovals.findCardByReason(E2E_APPROVALS.PENDING_RISK_DELETE.reason);
            expect(approverIndex, 'Department Head should see subordinate request on Pending Queue').toBeGreaterThanOrEqual(0);
            await deptHeadApprovals.expectStatus(approverIndex, E2E_APPROVALS.PENDING_RISK_DELETE.status);
            expect(await deptHeadApprovals.isApproveButtonVisible(approverIndex)).toBe(true);
            expect(await deptHeadApprovals.isRejectButtonVisible(approverIndex)).toBe(false);
        });

        test('Department Head sees own escalated request on My Requests without approve rights', async ({ deptHeadPage }) => {
            const approvalsPage = new ApprovalsPage(deptHeadPage);
            await approvalsPage.navigate();
            await approvalsPage.expectPageVisible();
            await approvalsPage.selectMyRequests();

            const index = await approvalsPage.findCardByReason(E2E_APPROVALS.PENDING_PRIORITY_DELETE.reason);
            expect(index, 'Department Head should see own escalated priority delete request').toBeGreaterThanOrEqual(0);
            await approvalsPage.expectStatus(index, E2E_APPROVALS.PENDING_PRIORITY_DELETE.status);
            expect(await approvalsPage.isApproveButtonVisible(index)).toBe(false);
            expect(await approvalsPage.isRejectButtonVisible(index)).toBe(false);
        });
    });

    test.describe('§5.3 Privileged Approval Triggers', () => {
        test('CRO sees pending_privileged status and Approve/Reject actions on escalated priority edit', async ({ croPage }) => {
            const approvalsPage = new ApprovalsPage(croPage);
            await approvalsPage.navigate();

            const index = await approvalsPage.findCardByReason(E2E_APPROVALS.PENDING_PRIVILEGED_EDIT.reason);
            expect(index, `Expected seeded privileged approval: ${E2E_APPROVALS.PENDING_PRIVILEGED_EDIT.reason}`).toBeGreaterThanOrEqual(0);
            await approvalsPage.expectStatus(index, 'pending_privileged');
            expect(await approvalsPage.isApproveButtonVisible(index)).toBe(true);
            expect(await approvalsPage.isRejectButtonVisible(index)).toBe(true);
        });

        test('Risk Manager sees pending_privileged status and Approve/Reject actions on escalated priority edit', async ({ riskManagerPage }) => {
            const approvalsPage = new ApprovalsPage(riskManagerPage);
            await approvalsPage.navigate();

            const index = await approvalsPage.findCardByReason(E2E_APPROVALS.PENDING_PRIVILEGED_EDIT.reason);
            expect(index, `Expected seeded privileged approval: ${E2E_APPROVALS.PENDING_PRIVILEGED_EDIT.reason}`).toBeGreaterThanOrEqual(0);
            await approvalsPage.expectStatus(index, 'pending_privileged');
            expect(await approvalsPage.isApproveButtonVisible(index)).toBe(true);
            expect(await approvalsPage.isRejectButtonVisible(index)).toBe(true);
        });
    });

    test.describe('Control Approval Routing', () => {
        test('Control archive approval renders control entity type and allows privileged resolution', async ({ riskManagerPage }) => {
            const approvalsPage = new ApprovalsPage(riskManagerPage);
            await approvalsPage.navigate();

            const index = await approvalsPage.findCardByReason(E2E_APPROVALS.PENDING_CONTROL_DELETE.reason);
            expect(index, `Expected seeded control approval: ${E2E_APPROVALS.PENDING_CONTROL_DELETE.reason}`).toBeGreaterThanOrEqual(0);

            const card = approvalsPage.getCard(index);
            const resourceType = await card.locator('span.text-eyebrow').first().textContent();
            expect(resourceType ?? '').toMatch(/(control|kontrola)/i);
            await approvalsPage.expectStatus(index, E2E_APPROVALS.PENDING_CONTROL_DELETE.status);
            expect(await approvalsPage.isApproveButtonVisible(index)).toBe(true);
            expect(await approvalsPage.isRejectButtonVisible(index)).toBe(true);
        });
    });
});
