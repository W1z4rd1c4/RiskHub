/**
 * E2E Tests for Priority Risk Edit Rule
 * Tests BUSINESS_LOGIC.md §6.2 - Priority Risk Edit Rule.
 *
 * Verifies deterministic priority-risk approval fixtures, proposed diff rendering,
 * requester vs privileged resolver actions, and direct priority-risk edit access.
 */
import { expect, test } from '../fixtures/auth.fixture';
import type { Page } from '@playwright/test';
import { E2E_APPROVALS, E2E_RISKS, E2E_SENSITIVE_APPROVALS } from '../fixtures/e2e-data';
import { ApprovalsPage } from '../pages/ApprovalsPage';
import { RisksPage } from '../pages/RisksPage';
import { expectSensitiveApproval } from './sensitiveApprovalAssertions';

async function expectPriorityEditApprovalWithDiff(page: Page): Promise<void> {
    const approvalsPage = new ApprovalsPage(page);
    await approvalsPage.navigate();

    const index = await approvalsPage.findCardByReason(E2E_APPROVALS.PENDING_PRIVILEGED_EDIT.reason);
    expect(index, `Expected seeded approval reason: ${E2E_APPROVALS.PENDING_PRIVILEGED_EDIT.reason}`).toBeGreaterThanOrEqual(0);
    await approvalsPage.expectStatus(index, E2E_APPROVALS.PENDING_PRIVILEGED_EDIT.status);
    expect(await approvalsPage.getActionType(index)).toContain(E2E_APPROVALS.PENDING_PRIVILEGED_EDIT.action);
    expect(await approvalsPage.isApproveButtonVisible(index)).toBe(true);
    expect(await approvalsPage.isRejectButtonVisible(index)).toBe(true);

    await approvalsPage.expandChanges(index);
    const changes = approvalsPage.getCard(index).getByTestId(/^approval-legacy-changes-/);
    await expect(changes).toBeVisible();
    await expect(changes).toContainText('Original description');
    await expect(changes).toContainText('Updated by E2E test');
}

test.describe('Priority Risk Edit Rule (§6.2)', () => {
    test('Escalated priority risk edit renders proposed diff and allows Risk Manager and CRO resolution', async ({ riskManagerPage, croPage }) => {
        await expectPriorityEditApprovalWithDiff(riskManagerPage);
        await expectPriorityEditApprovalWithDiff(croPage);
    });

    test('Privileged CRO can open priority risk detail with direct Edit access', async ({ croPage }) => {
        const risksPage = new RisksPage(croPage);
        await risksPage.navigate();
        await risksPage.search(E2E_RISKS.PRIORITY_PRIVILEGED_APPROVAL.code);
        await risksPage.openRowByText(E2E_RISKS.PRIORITY_PRIVILEGED_APPROVAL.name);

        const editButton = croPage.getByRole('button', { name: /^(Edit risk|Upravit riziko)$/i });
        await expect(editButton).toBeVisible();
    });

    test('Non-privileged Department Head priority downgrade stays queued without self-approval rights', async ({ riskManagerPage, deptHeadPage }) => {
        await expectSensitiveApproval(riskManagerPage, E2E_SENSITIVE_APPROVALS.RISK_PRIORITY_DOWNGRADE);

        const deptHeadApprovals = new ApprovalsPage(deptHeadPage);
        await deptHeadApprovals.navigate();
        await deptHeadApprovals.selectMyRequests();

        const index = await deptHeadApprovals.findCardByReason(E2E_SENSITIVE_APPROVALS.RISK_PRIORITY_DOWNGRADE.reason);
        expect(index).toBeGreaterThanOrEqual(0);
        await deptHeadApprovals.expectStatus(index, E2E_SENSITIVE_APPROVALS.RISK_PRIORITY_DOWNGRADE.status);
        expect(await deptHeadApprovals.isApproveButtonVisible(index)).toBe(false);
        expect(await deptHeadApprovals.isRejectButtonVisible(index)).toBe(false);
        expect(await deptHeadApprovals.isCancelButtonVisible(index)).toBe(true);
    });
});
