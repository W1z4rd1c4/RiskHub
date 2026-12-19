/**
 * E2E Tests for Self-Approval Prevention & Cancellation
 * Tests BUSINESS_LOGIC.md §5.4 and §5.6
 *
 * Coverage:
 * - Self-approval prevention for Employee and Department Head requesters
 * - Cancellation visibility for request creator and privileged resolvers
 * - Cannot cancel or resolve terminal states (approved/rejected/cancelled)
 * - History shows semantic resolution metadata for resolved requests
 */
import { test, expect } from '../fixtures/auth.fixture';
import { E2E_APPROVALS } from '../fixtures/e2e-data';
import { ApprovalsPage } from '../pages/ApprovalsPage';

test.describe('Self-Approval Prevention & Cancellation', () => {
    test.describe('§5.4 Self-Approval Prevention', () => {
        test('User cannot approve their own request', async ({ employeePage }) => {
            const approvalsPage = new ApprovalsPage(employeePage);
            await approvalsPage.navigate();
            await approvalsPage.selectMyRequests();

            const index = await approvalsPage.findCardByReason(E2E_APPROVALS.PENDING_RISK_DELETE.reason);
            expect(index, 'Employee should see their own pending risk delete request').toBeGreaterThanOrEqual(0);
            await approvalsPage.expectStatus(index, E2E_APPROVALS.PENDING_RISK_DELETE.status);

            expect(await approvalsPage.isApproveButtonVisible(index)).toBe(false);
            expect(await approvalsPage.isRejectButtonVisible(index)).toBe(false);
        });

        test('Department Head cannot approve own department requests if they are requester', async ({ deptHeadPage }) => {
            const approvalsPage = new ApprovalsPage(deptHeadPage);
            await approvalsPage.navigate();
            await approvalsPage.selectMyRequests();

            const index = await approvalsPage.findCardByReason(E2E_APPROVALS.PENDING_PRIORITY_DELETE.reason);
            expect(index, 'Dept Head should see their own pending priority delete request').toBeGreaterThanOrEqual(0);
            await approvalsPage.expectStatus(index, E2E_APPROVALS.PENDING_PRIORITY_DELETE.status);

            expect(await approvalsPage.isApproveButtonVisible(index)).toBe(false);
            expect(await approvalsPage.isRejectButtonVisible(index)).toBe(false);
        });
    });

    test.describe('§5.6 Request Cancellation & History', () => {
        test('Creator can cancel their pending request', async ({ employeePage }) => {
            const approvalsPage = new ApprovalsPage(employeePage);
            await approvalsPage.navigate();
            await approvalsPage.selectMyRequests();

            const index = await approvalsPage.findCardByReason(E2E_APPROVALS.PENDING_RISK_DELETE.reason);
            expect(index, 'Employee should see their own pending request').toBeGreaterThanOrEqual(0);
            await approvalsPage.expectStatus(index, E2E_APPROVALS.PENDING_RISK_DELETE.status);

            expect(await approvalsPage.isCancelButtonVisible(index)).toBe(true);
        });

        test('Privileged resolver sees cancellation on an independent legacy request', async ({ riskManagerPage }) => {
            const approvalsPage = new ApprovalsPage(riskManagerPage);
            await approvalsPage.navigate();

            // Governed proposals and own requests have different resolver contracts.
            const index = await approvalsPage.findCardByReason(E2E_APPROVALS.PENDING_RISK_DELETE.reason);
            expect(index).toBeGreaterThanOrEqual(0);
            await approvalsPage.expectStatus(index, E2E_APPROVALS.PENDING_RISK_DELETE.status);
            expect(await approvalsPage.isCancelButtonVisible(index)).toBe(true);
            expect(await approvalsPage.isApproveButtonVisible(index)).toBe(true);
            expect(await approvalsPage.isRejectButtonVisible(index)).toBe(true);
        });

        test('Cannot cancel terminal states (approved/rejected/cancelled)', async ({ riskManagerPage }) => {
            const approvalsPage = new ApprovalsPage(riskManagerPage);
            await approvalsPage.navigate();
            await approvalsPage.selectHistory();

            const count = await approvalsPage.getApprovalCount();
            expect(count, 'Expected seeded resolved approval history records').toBeGreaterThan(0);

            let checkedTerminal = false;
            for (let i = 0; i < count; i++) {
                const status = await approvalsPage.getStatus(i);
                if (status === 'approved' || status === 'rejected' || status === 'cancelled') {
                    expect(await approvalsPage.isCancelButtonVisible(i)).toBe(false);
                    expect(await approvalsPage.isApproveButtonVisible(i)).toBe(false);
                    expect(await approvalsPage.isRejectButtonVisible(i)).toBe(false);
                    checkedTerminal = true;
                    break;
                }
            }
            expect(checkedTerminal, 'Expected at least one terminal approval in History tab').toBe(true);
        });

        test('History shows resolution details for resolved requests', async ({ riskManagerPage }) => {
            const approvalsPage = new ApprovalsPage(riskManagerPage);
            await approvalsPage.navigate();
            await approvalsPage.selectHistory();

            const count = await approvalsPage.getApprovalCount();
            expect(count, 'Expected seeded resolved approval history records').toBeGreaterThan(0);

            let checkedResolved = false;
            for (let i = 0; i < count; i++) {
                const status = await approvalsPage.getStatus(i);
                if (status === 'approved' || status === 'rejected') {
                    const card = approvalsPage.getCard(i);
                    const resolutionInfo = card.getByText(/Approved on|Rejected on|Schváleno|Zamítnuto/i).first();
                    await expect(resolutionInfo).toBeVisible();
                    checkedResolved = true;
                    break;
                }
            }
            expect(checkedResolved, 'Expected at least one approved or rejected record in History tab').toBe(true);
        });
    });
});
