/**
 * E2E Tests for Clearing to NULL Special Case
 * Tests BUSINESS_LOGIC.md §6.3 - Clearing sensitive values to NULL.
 */
import { expect, test } from '../fixtures/auth.fixture';
import { E2E_SENSITIVE_APPROVALS } from '../fixtures/e2e-data';
import { ApprovalsPage } from '../pages/ApprovalsPage';
import { expectSensitiveApproval } from './sensitiveApprovalAssertions';

test.describe('Clearing to NULL Special Case (§6.3)', () => {
    test('Pending owner_id NULL-clearing approval renders Old Value -> Not set diff and allows privileged resolution', async ({ riskManagerPage }) => {
        await expectSensitiveApproval(riskManagerPage, E2E_SENSITIVE_APPROVALS.RISK_OWNER_CLEAR);

        const approvalsPage = new ApprovalsPage(riskManagerPage);
        const index = await approvalsPage.findCardByReason(E2E_SENSITIVE_APPROVALS.RISK_OWNER_CLEAR.reason);
        expect(index).toBeGreaterThanOrEqual(0);
        expect(await approvalsPage.isApproveButtonVisible(index)).toBe(true);
        expect(await approvalsPage.isRejectButtonVisible(index)).toBe(true);
    });

    test('Requester sees pending NULL-clearing request on My Requests with Cancel only', async ({ deptHeadPage }) => {
        const approvalsPage = new ApprovalsPage(deptHeadPage);
        await approvalsPage.navigate();
        await approvalsPage.selectMyRequests();

        const index = await approvalsPage.findCardByReason(E2E_SENSITIVE_APPROVALS.RISK_OWNER_CLEAR.reason);
        expect(index, 'Ops Dept Head should see their seeded owner NULL-clearing request').toBeGreaterThanOrEqual(0);
        await approvalsPage.expectStatus(index, E2E_SENSITIVE_APPROVALS.RISK_OWNER_CLEAR.status);
        expect(await approvalsPage.isApproveButtonVisible(index)).toBe(false);
        expect(await approvalsPage.isRejectButtonVisible(index)).toBe(false);
        expect(await approvalsPage.isCancelButtonVisible(index)).toBe(true);
    });
});
