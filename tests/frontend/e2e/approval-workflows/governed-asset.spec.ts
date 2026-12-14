/** Issue #86 — protected Asset lifecycle and Asset-only composite proposals. */
import AxeBuilder from '@axe-core/playwright';
import type { Locator, Page, Response } from '@playwright/test';

import { expect, test } from '../fixtures/auth.fixture';
import { E2E_ASSETS } from '../fixtures/e2e-data';
import { getApiBaseUrl, getDemoToken } from '../helpers/api-auth';
import { assertZeroAxeFindings, toFindings, WCAG_TAGS } from '../helpers/axeBaseline';
import {
    cleanupGovernedProcessFixture,
    cleanupWithoutMaskingPrimaryFailure,
    createAssetViaApi,
    createProcessViaApi,
    ensureAssetArchived,
    getAssetByName,
} from '../helpers/ict-register';
import { waitForDataLoad } from '../helpers/wait';
import { ApprovalsPage } from '../pages/ApprovalsPage';

const APPROVAL_CARD = '.space-y-4 [data-slot="card"]';

async function getAssetBusinessOwnerId(assetId: number): Promise<number> {
    const token = await getDemoToken({
        email: 'risk.manager@riskhub.local',
        fallbackUserIds: [3],
    });
    const response = await fetch(`${getApiBaseUrl()}/api/v1/assets/${assetId}`, {
        headers: { Authorization: `Bearer ${token}` },
    });
    if (!response.ok) {
        throw new Error(`Failed to load Asset ${assetId}: ${response.status}`);
    }
    const asset = await response.json() as { business_owner_user_id: number };
    return asset.business_owner_user_id;
}

async function openQueuedRequest(page: Page, response: Response): Promise<void> {
    const queued = await response.json() as { approval_id: number };
    expect(queued.approval_id).toBeGreaterThan(0);
    const href = `/approvals?tab=mine&approvalId=${queued.approval_id}`;
    await expect(page.getByTestId('approval-queued-notice')).toBeVisible();
    const link = page.getByTestId('approval-queued-notice-link');
    await expect(link).toHaveAttribute('href', href);
    await link.click();
    await expect(page).toHaveURL(href);
}

async function requestCard(page: Page, reason: string): Promise<Locator> {
    const card = page.locator(APPROVAL_CARD).filter({ hasText: reason }).first();
    await expect(card).toBeVisible();
    return card;
}

async function approveRequest(page: Page, reason: string): Promise<void> {
    await page.goto('/approvals');
    await waitForDataLoad(page);
    const card = await requestCard(page, reason);
    await card.getByRole('button', { name: /Approve|Schválit/ }).click();
    const dialog = page.getByRole('dialog', { name: /Approve request|Schválit žádost/ });
    await dialog.getByRole('textbox', {
        name: /Please provide a reason for this decision|Uveďte prosím důvod tohoto rozhodnutí/,
    }).fill(`Independent Asset approval: ${reason}`);
    const resolved = page.waitForResponse((response) => (
        response.request().method() === 'POST'
        && /\/api\/v1\/approvals\/\d+\/approve$/.test(new URL(response.url()).pathname)
    ));
    await dialog.getByRole('button', { name: /Approve|Schválit/ }).click();
    expect((await resolved).status()).toBe(200);
}

async function submitGovernedDialog(
    page: Page,
    reason: string,
    trigger: () => Promise<void>,
    responseMatches: (response: Response) => boolean,
): Promise<void> {
    await trigger();
    const dialog = page.getByRole('alertdialog');
    await dialog.getByRole('textbox', { name: /Request reason|Důvod žádosti/ }).fill(reason);
    const submitted = page.waitForResponse(responseMatches);
    await dialog.getByRole('button', { name: /Continue|Pokračovat|Archive|Archivovat/ }).click();
    const response = await submitted;
    expect(response.status()).toBe(202);
    await openQueuedRequest(page, response);
}

test.describe('Governed protected Asset workflow (#86)', () => {
    test.describe.configure({ mode: 'serial' });

    test('accountability reassignment requires a reason and applies only after independent approval', async ({
        riskManagerPage,
        croPage,
    }) => {
        const assetName = `E2E-ACCOUNTABILITY-ASSET-${Date.now()}`;
        const reason = `Transfer Asset accountability ${assetName}`;
        const asset = await createAssetViaApi({ name: assetName });

        try {
            const originalBusinessOwnerId = await getAssetBusinessOwnerId(asset.id);

            await riskManagerPage.goto(`/assets/${asset.id}/edit`);
            await waitForDataLoad(riskManagerPage);
            await riskManagerPage.getByTestId('asset-form-business-owner').click();
            await riskManagerPage.getByRole('option')
                .filter({ hasText: 'ops.analyst@riskhub.local' })
                .first()
                .click();
            await riskManagerPage.getByTestId('asset-form-submit').click();
            await expect(riskManagerPage.getByTestId('asset-form-request-reason'))
                .toHaveAttribute('aria-invalid', 'true');
            await riskManagerPage.getByTestId('asset-form-request-reason').fill(reason);
            const queued = riskManagerPage.waitForResponse((response) => (
                response.request().method() === 'PATCH'
                && new URL(response.url()).pathname === `/api/v1/assets/${asset.id}`
            ));
            await riskManagerPage.getByTestId('asset-form-submit').click();
            expect((await queued).status()).toBe(202);

            const requesterApprovals = new ApprovalsPage(riskManagerPage);
            await requesterApprovals.navigate();
            await requesterApprovals.selectMyRequests();
            await expect(requesterApprovals.approvalCards.filter({ hasText: reason })).toHaveCount(1);
            expect(await getAssetBusinessOwnerId(asset.id)).toBe(originalBusinessOwnerId);

            await riskManagerPage.goto(`/assets/${asset.id}`);
            const pending = riskManagerPage.getByTestId('asset-pending-change');
            await expect(pending).toBeVisible();
            await expect(pending.getByTestId('asset-pending-change-diff')).toContainText('Jana Horáková');

            const resolverApprovals = new ApprovalsPage(croPage);
            await resolverApprovals.navigate();
            const requestIndex = await resolverApprovals.findCardByReason(reason);
            await resolverApprovals.clickApprove(requestIndex);
            await resolverApprovals.submitResolution(`Approve ${reason}`, 'approve');

            await expect.poll(
                () => getAssetBusinessOwnerId(asset.id),
            ).not.toBe(originalBusinessOwnerId);
        } finally {
            await ensureAssetArchived(assetName, true).catch(() => undefined);
        }
    });

    test('rowless creation, immutable edit, and archive activate only after approval', async ({
        riskManagerPage,
        croPage,
        employeePage,
    }) => {
        test.setTimeout(240_000);
        const assetName = `E2E-GOV-ASSET-${Date.now()}`;
        const createReason = `Create protected Asset ${assetName}`;

        await riskManagerPage.goto('/assets/new');
        await waitForDataLoad(riskManagerPage);
        await riskManagerPage.getByTestId('asset-form-name').fill(assetName);
        await riskManagerPage.getByTestId('asset-form-business-owner').click();
        await riskManagerPage.getByRole('option').filter({ hasText: 'ops.head@riskhub.local' }).first().click();
        await riskManagerPage.getByTestId('asset-form-ict-owner').click();
        await riskManagerPage.getByRole('option').filter({ hasText: 'it.head@riskhub.local' }).first().click();
        await riskManagerPage.getByTestId('asset-form-owner-department').click();
        await riskManagerPage.getByRole('option').filter({ hasText: 'Operations' }).first().click();
        await riskManagerPage.getByTestId('asset-form-preliminary-criticality').click();
        await riskManagerPage.getByRole('option', { name: /Critical|Kritická/, exact: true }).click();
        await riskManagerPage.getByTestId('asset-form-request-reason').fill(createReason);
        const createdProposal = riskManagerPage.waitForResponse((response) => (
            response.request().method() === 'POST'
            && new URL(response.url()).pathname === '/api/v1/assets'
        ));
        await riskManagerPage.getByTestId('asset-form-submit').click();
        const createdResponse = await createdProposal;
        expect(createdResponse.status()).toBe(202);
        expect(await getAssetByName(assetName)).toBeNull();
        // D12 / PM-2 keeps rowless creation on the register with the exact request link.
        await expect(riskManagerPage).toHaveURL(/\/assets(?:\?.*)?$/);
        await openQueuedRequest(riskManagerPage, createdResponse);

        const ownCard = await requestCard(riskManagerPage, createReason);
        await expect(ownCard.getByRole('button', { name: /Approve|Schválit/ })).toHaveCount(0);
        await approveRequest(croPage, createReason);
        await expect.poll(async () => (await getAssetByName(assetName))?.id ?? null).not.toBeNull();
        const asset = await getAssetByName(assetName);
        expect(asset).not.toBeNull();

        const editReason = `Edit protected Asset ${assetName}`;
        await riskManagerPage.goto(`/assets/${asset!.id}/edit`);
        await waitForDataLoad(riskManagerPage);
        await riskManagerPage.getByTestId('asset-form-notes').fill('Proposed protected Asset notes');
        await riskManagerPage.getByTestId('asset-form-request-reason').fill(editReason);
        const editedProposal = riskManagerPage.waitForResponse((response) => (
            response.request().method() === 'PATCH'
            && new URL(response.url()).pathname === `/api/v1/assets/${asset!.id}`
        ));
        await riskManagerPage.getByTestId('asset-form-submit').click();
        expect((await editedProposal).status()).toBe(202);
        await riskManagerPage.goto(`/assets/${asset!.id}`);
        const pending = riskManagerPage.getByTestId('asset-pending-change');
        await expect(pending).toBeVisible();
        await expect(pending.getByTestId('asset-pending-change-diff')).toContainText('Proposed protected Asset notes');
        // The shell renders only the pending authority supplied for this actor.
        const employeeRead = employeePage.waitForResponse((response) => (
            response.request().method() === 'GET'
            && new URL(response.url()).pathname === `/api/v1/assets/${asset!.id}`
        ));
        await employeePage.goto(`/assets/${asset!.id}`);
        const employeeResponse = await employeeRead;
        expect(employeeResponse.status()).toBe(200);
        const employeeAsset = await employeeResponse.json() as {
            pending_change: { capabilities: { can_cancel: boolean; can_view_diff: boolean } };
        };
        expect(employeeAsset.pending_change.capabilities).toEqual({ can_cancel: false, can_view_diff: false });
        const restrictedPending = employeePage.getByTestId('asset-pending-change');
        await expect(restrictedPending).toBeVisible();
        await expect(restrictedPending.getByTestId('asset-pending-change-diff')).toHaveCount(0);
        await expect(restrictedPending.getByRole('button', { name: /Cancel/i })).toHaveCount(0);
        await expect(restrictedPending).not.toContainText('Proposed protected Asset notes');
        await pending.getByRole('button', { name: /Cancel/i }).click();
        const cancellation = riskManagerPage.getByRole('alertdialog');
        await expect(cancellation).toContainText(assetName);
        await cancellation.getByRole('button', { name: /^(Cancel|Zrušit)$/ }).click();
        await expect(pending).toBeVisible();

        const analysis = await new AxeBuilder({ page: riskManagerPage })
            .withTags([...WCAG_TAGS])
            .include('[data-testid="asset-pending-change"]')
            .analyze();
        assertZeroAxeFindings(toFindings(analysis.violations), 'governed Asset pending change');
        await approveRequest(croPage, editReason);

        const archiveReason = `Archive protected Asset ${assetName}`;
        await riskManagerPage.goto(`/assets/${asset!.id}`);
        await waitForDataLoad(riskManagerPage);
        await submitGovernedDialog(
            riskManagerPage,
            archiveReason,
            () => riskManagerPage.getByTestId('asset-detail-archive').click(),
            (response) => response.request().method() === 'DELETE'
                && new URL(response.url()).pathname === `/api/v1/assets/${asset!.id}`,
        );
        expect((await getAssetByName(assetName))?.is_archived).not.toBe(true);
        await approveRequest(croPage, archiveReason);
        await expect.poll(async () => (await getAssetByName(assetName))?.is_archived).toBe(true);
    });

    test('Asset-only protected Process link exposes composite Asset impact before apply', async ({
        riskManagerPage,
        croPage,
    }) => {
        const stamp = Date.now();
        const asset = await getAssetByName(E2E_ASSETS.CLAIMS_DATABASE.name);
        expect(asset).not.toBeNull();
        const process = await createProcessViaApi({
            l0_area: 'Operations',
            l1_process: `E2E-NON-CIF-${stamp}`,
            cif_override: 'no',
        });
        const reason = `Asset-only composite ${stamp}`;
        let primaryFailure: unknown;
        try {
            await riskManagerPage.goto(`/assets/${asset!.id}`);
            await waitForDataLoad(riskManagerPage);
            await riskManagerPage.getByTestId('asset-process-link-select').click();
            await riskManagerPage.getByRole('option', { name: new RegExp(process.l1_process) }).click();
            await submitGovernedDialog(
                riskManagerPage,
                reason,
                () => riskManagerPage.getByTestId('asset-process-link-add').click(),
                (response) => response.request().method() === 'POST'
                    && new URL(response.url()).pathname === `/api/v1/assets/${asset!.id}/process-links`,
            );
            const card = await requestCard(riskManagerPage, reason);
            await expect(card.getByTestId(/approval-governed-mutation-/)).toContainText(asset!.name);
            await riskManagerPage.goto(`/assets/${asset!.id}`);
            await expect(riskManagerPage.getByTestId('asset-process-links').getByText(process.l1_process))
                .toHaveCount(0);
            await approveRequest(croPage, reason);
            await riskManagerPage.goto(`/assets/${asset!.id}`);
            await expect(riskManagerPage.getByTestId('asset-process-links').getByText(process.l1_process))
                .toBeVisible();
        } catch (error) {
            primaryFailure = error;
            throw error;
        } finally {
            await cleanupWithoutMaskingPrimaryFailure(
                primaryFailure,
                () => cleanupGovernedProcessFixture({
                    processName: process.l1_process,
                    additionalScenarioKeys: [
                        'protected_asset_edit',
                        'protected_vendor_edit',
                    ],
                }),
                test.info(),
            );
        }
    });
});
