import { test, expect } from '../fixtures/auth.fixture';
import { E2E_APPROVALS } from '../fixtures/e2e-data';
import { ApprovalsPage } from '../pages/ApprovalsPage';

test.describe('Approval Status Flow (Deterministic)', () => {
    test('action type comes from the action badge, not request-reason prose', async ({ page }) => {
        await page.setContent(`
            <div class="space-y-4">
                <article data-testid="approval-card">
                    <span class="rounded border">Create</span>
                    <p>Re: Please edit this request after review.</p>
                </article>
            </div>
        `);

        const approvalsPage = new ApprovalsPage(page);
        expect(await approvalsPage.getActionType(0)).toBe('create');
    });

    test('status comes from the shared badge without typography classes or reason prose', async ({ page }) => {
        const statuses = [
            ['Pending', 'pending'],
            ['Pending Privileged Review', 'pending_privileged'],
            ['Approved', 'approved'],
            ['Rejected', 'rejected'],
            ['Cancelled', 'cancelled'],
            ['Expired', 'expired'],
            ['Čeká', 'pending'],
            ['Čeká na privilegované schválení', 'pending_privileged'],
            ['Schváleno', 'approved'],
            ['Zamítnuto', 'rejected'],
            ['Zrušeno', 'cancelled'],
            ['Vypršelo', 'expired'],
        ];
        await page.setContent(`<div class="space-y-4">${statuses.map(([label]) => `
            <article data-testid="approval-card">
                <span data-tone="info">Update</span>
                <p>Re: Approved after pending privileged review.</p>
                <span data-tone="neutral">${label}</span>
            </article>
        `).join('')}</div>`);

        const approvalsPage = new ApprovalsPage(page);
        for (const [index, [, status]] of statuses.entries()) {
            expect(await approvalsPage.getStatus(index)).toBe(status);
        }
    });

    test('Risk Manager sees seeded pending approval requests', async ({ riskManagerPage }) => {
        const approvalsPage = new ApprovalsPage(riskManagerPage);
        await approvalsPage.navigate();
        await approvalsPage.expectPageVisible();

        const pendingDeleteIndex = await approvalsPage.findCardByReason(
            E2E_APPROVALS.PENDING_RISK_DELETE.reason,
        );
        expect(pendingDeleteIndex).toBeGreaterThanOrEqual(0);
        await approvalsPage.expectStatus(pendingDeleteIndex, E2E_APPROVALS.PENDING_RISK_DELETE.status);
    });

    test('Risk Manager sees pending privileged seeded request', async ({ riskManagerPage }) => {
        const approvalsPage = new ApprovalsPage(riskManagerPage);
        await approvalsPage.navigate();

        const privilegedIndex = await approvalsPage.findCardByReason(
            E2E_APPROVALS.PENDING_PRIVILEGED_EDIT.reason,
        );
        expect(privilegedIndex).toBeGreaterThanOrEqual(0);

        const status = await approvalsPage.getStatus(privilegedIndex);
        expect(status).toBe(E2E_APPROVALS.PENDING_PRIVILEGED_EDIT.status);
        await expect(approvalsPage.getCard(privilegedIndex).locator('button[title="Approve"]')).toBeVisible();
    });

    test('Primary approver row shows approve but not reject', async ({ deptHeadPage }) => {
        const approvalsPage = new ApprovalsPage(deptHeadPage);
        await approvalsPage.navigate();

        const primaryIndex = await approvalsPage.findCardByReason(
            E2E_APPROVALS.PENDING_RISK_DELETE.reason,
        );
        expect(primaryIndex).toBeGreaterThanOrEqual(0);

        expect(await approvalsPage.isApproveButtonVisible(primaryIndex)).toBe(true);
        expect(await approvalsPage.isRejectButtonVisible(primaryIndex)).toBe(false);
    });

    test('Employee My Requests tab shows seeded request created by employee', async ({ employeePage }) => {
        const approvalsPage = new ApprovalsPage(employeePage);
        await approvalsPage.navigate();
        await approvalsPage.selectMyRequests();

        const cardIndex = await approvalsPage.findCardByReason(E2E_APPROVALS.PENDING_RISK_DELETE.reason);
        expect(cardIndex).toBeGreaterThanOrEqual(0);
    });

    test('History tab is accessible and status values are valid', async ({ riskManagerPage }) => {
        const approvalsPage = new ApprovalsPage(riskManagerPage);
        await approvalsPage.navigate();
        await approvalsPage.selectHistory();

        const count = await approvalsPage.getApprovalCount();
        if (count === 0) {
            // History can be empty on a fresh DB; deterministic and acceptable.
            expect(count).toBe(0);
            return;
        }

        const status = await approvalsPage.getStatus(0);
        expect(['approved', 'rejected', 'cancelled', 'pending', 'pending_privileged']).toContain(status);
    });
});
