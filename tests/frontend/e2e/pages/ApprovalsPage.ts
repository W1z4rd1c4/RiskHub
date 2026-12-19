/**
 * Approvals Page Object Model
 * Handles the Approvals list and interaction operations
 */
import type { Page, Locator} from '@playwright/test';
import { expect } from '@playwright/test';
import { waitForDataLoad } from '../helpers/wait';

export class ApprovalsPage {
    readonly page: Page;

    constructor(page: Page) {
        this.page = page;
    }

    // ─────────────────────────────────────────────────────────────
    // Locators
    // ─────────────────────────────────────────────────────────────

    get pageTitle(): Locator {
        return this.page.getByRole('heading', { name: /Approvals|Schválení/ });
    }

    get pendingQueueTab(): Locator {
        return this.page.getByRole('tab', { name: /^(Pending Queue|Fronta čekajících)$/ });
    }

    get myRequestsTab(): Locator {
        return this.page.getByRole('tab', { name: /^(My Requests|Moje žádosti)$/ });
    }

    get historyTab(): Locator {
        return this.page.getByRole('tab', { name: /^(History|Historie)$/ });
    }

    get loadingSpinner(): Locator {
        return this.page.locator('.animate-spin');
    }

    get emptyState(): Locator {
        return this.page.locator('.border-dashed').first();
    }

    get approvalCards(): Locator {
        // One approval request card of the list (`ApprovalList`). Neither the `glass` utility nor the
        // generic `data-slot="card"` identifies it: other cards (a register's pending-creation panel
        // that the requester has just left, nested surfaces) also hold the request reason and a
        // "Cancel request" action.
        return this.page.getByTestId('approval-card');
    }

    get resolutionDialog(): Locator {
        return this.page.getByRole('dialog', {
            name: /Approve request|Reject request|Schválit žádost|Zamítnout žádost/,
        });
    }

    get resolutionNotesInput(): Locator {
        return this.resolutionDialog.getByRole('textbox', {
            name: /Please provide a reason for this decision|Uveďte prosím důvod tohoto rozhodnutí/,
        });
    }

    get dialogApproveButton(): Locator {
        return this.resolutionDialog.locator('button:has-text("Approve"), button:has-text("Schválit")');
    }

    get dialogRejectButton(): Locator {
        return this.resolutionDialog.locator('button:has-text("Reject"), button:has-text("Zamítnout")');
    }

    get dialogCancelButton(): Locator {
        return this.resolutionDialog.getByRole('button', { name: /^(Close|Zavřít|Cancel|Zrušit)$/i });
    }

    // ─────────────────────────────────────────────────────────────
    // Actions
    // ─────────────────────────────────────────────────────────────

    async navigate(): Promise<void> {
        await this.page.goto('/approvals');
        await this.waitForApprovalsReady();
    }

    async selectPendingQueue(): Promise<void> {
        if (await this.pendingQueueTab.getAttribute('aria-selected') === 'true') {
            await this.waitForApprovalsReady();
            return;
        }
        await Promise.all([
            this.waitForApprovalsResponse({ status: 'pending', myRequests: false }),
            this.pendingQueueTab.click(),
        ]);
        await this.waitForActiveTab(this.pendingQueueTab);
        await this.waitForApprovalsReady();
    }

    async selectMyRequests(): Promise<void> {
        if (await this.myRequestsTab.getAttribute('aria-selected') === 'true') {
            await this.waitForApprovalsReady();
            return;
        }
        await Promise.all([
            this.waitForApprovalsResponse({ myRequests: true }),
            this.myRequestsTab.click(),
        ]);
        await this.waitForActiveTab(this.myRequestsTab);
        await this.waitForApprovalsReady();
    }

    async selectHistory(): Promise<void> {
        if (await this.historyTab.getAttribute('aria-selected') === 'true') {
            await this.waitForApprovalsReady();
            return;
        }
        await Promise.all([
            this.waitForApprovalsResponse({ myRequests: false }),
            this.historyTab.click(),
        ]);
        await this.waitForActiveTab(this.historyTab);
        await this.waitForApprovalsReady();
    }

    private async waitForActiveTab(tab: Locator, timeout = 15000): Promise<void> {
        await expect(tab).toHaveAttribute('aria-selected', 'true', { timeout });
    }

    private async waitForApprovalsResponse(expected: { status?: string; myRequests?: boolean }, timeout = 15000): Promise<void> {
        await this.page.waitForResponse((response) => {
            if (response.request().method() !== 'GET') return false;
            if (!response.url().includes('/api/v1/approvals')) return false;

            try {
                const url = new URL(response.url());
                const status = url.searchParams.get('status');
                const myRequests = url.searchParams.get('my_requests') === 'true';

                if (expected.status !== undefined && status !== expected.status) return false;
                if (expected.status === undefined && status !== null) return false;
                return myRequests === Boolean(expected.myRequests);
            } catch {
                return false;
            }
        }, { timeout });
    }

    async waitForApprovalsReady(timeout = 15000): Promise<void> {
        await waitForDataLoad(this.page, timeout);
        // A single alternative locator stops when either rendered state is ready;
        // racing two waits leaves the losing branch running until page teardown.
        await this.approvalCards.first().or(this.emptyState).first().waitFor({
            state: 'visible',
            timeout,
        });
    }

    async getApprovalCount(): Promise<number> {
        await this.waitForApprovalsReady();
        return await this.approvalCards.count();
    }

    /**
     * Get the nth approval card (0-indexed)
     */
    getCard(index: number): Locator {
        return this.approvalCards.nth(index);
    }

    /**
     * Get the resource name from an approval card
     */
    async getResourceName(index: number): Promise<string> {
        const card = this.getCard(index);
        return await card.locator('h3').textContent() ?? '';
    }

    /**
     * Get the status badge text from an approval card
     */
    async getStatus(index: number): Promise<string> {
        const card = this.getCard(index);
        // ApprovalList uses the shared Badge; status labels are no longer uppercase.
        const statusBadge = card.locator('span[data-tone]').filter({
            hasText: /^(Pending|Čeká|Pending privileged review|Čeká na privilegované schválení|Approved|Schváleno|Rejected|Zamítnuto|Cancelled|Zrušeno|Expired|Vypršelo)$/i,
        });
        const label = (await statusBadge.textContent() ?? '').toLowerCase().trim();
        const statuses: Record<string, string> = {
            'pending': 'pending',
            'čeká': 'pending',
            'pending privileged review': 'pending_privileged',
            'čeká na privilegované schválení': 'pending_privileged',
            'approved': 'approved',
            'schváleno': 'approved',
            'rejected': 'rejected',
            'zamítnuto': 'rejected',
            'cancelled': 'cancelled',
            'zrušeno': 'cancelled',
            'expired': 'expired',
            'vypršelo': 'expired',
        };
        return statuses[label] ?? label;
    }

    /**
     * Get the action type (delete/edit) from an approval card
     */
    async getActionType(index: number): Promise<string> {
        const card = this.getCard(index);
        const actionBadge = card.locator('span.rounded.border').first();
        const label = (await actionBadge.textContent() ?? '').toLowerCase().trim();
        const actions: Record<string, string> = {
            'create': 'create',
            'vytvoření': 'create',
            'update': 'edit',
            'aktualizace': 'edit',
            'delete': 'delete',
            'smazání': 'delete',
            'archive': 'archive',
            'archivace': 'archive',
            'add link': 'link_add',
            'přidání vazby': 'link_add',
            'update link': 'link_update',
            'aktualizace vazby': 'link_update',
            'remove link': 'link_remove',
            'odebrání vazby': 'link_remove',
        };
        return actions[label] ?? '';
    }

    /**
     * Check if the approve button is visible on the nth card
     */
    async isApproveButtonVisible(index: number): Promise<boolean> {
        const card = this.getCard(index);
        const approveBtn = card.locator('button[title="Approve"], button[title="Schválit"]');
        return await approveBtn.isVisible();
    }

    /**
     * Check if the reject button is visible on the nth card
     */
    async isRejectButtonVisible(index: number): Promise<boolean> {
        const card = this.getCard(index);
        const rejectBtn = card.locator('button[title="Reject"], button[title="Zamítnout"]');
        return await rejectBtn.isVisible();
    }

    /**
     * Check if the cancel button is visible on the nth card
     */
    async isCancelButtonVisible(index: number): Promise<boolean> {
        const card = this.getCard(index);
        const cancelBtn = card.locator('button[title="Cancel request"], button[title="Zrušit žádost"]');
        return await cancelBtn.isVisible();
    }

    /**
     * Click the approve button on the nth card
     */
    async clickApprove(index: number): Promise<void> {
        const card = this.getCard(index);
        await card.locator('button[title="Approve"], button[title="Schválit"]').click();
        await expect(this.resolutionDialog).toBeVisible();
    }

    /**
     * Click the reject button on the nth card
     */
    async clickReject(index: number): Promise<void> {
        const card = this.getCard(index);
        await card.locator('button[title="Reject"], button[title="Zamítnout"]').click();
        await expect(this.resolutionDialog).toBeVisible();
    }

    /**
     * Click the cancel button on the nth card
     */
    async clickCancel(index: number): Promise<void> {
        const card = this.getCard(index);
        this.page.once('dialog', dialog => dialog.accept());
        await card.locator('button[title="Cancel request"], button[title="Zrušit žádost"]').click();
        await waitForDataLoad(this.page);
    }

    /**
     * Submit resolution (approve or reject) with notes
     */
    async submitResolution(notes: string, action: 'approve' | 'reject'): Promise<void> {
        await this.resolutionNotesInput.fill(notes);
        if (action === 'approve') {
            await this.dialogApproveButton.click();
        } else {
            await this.dialogRejectButton.click();
        }
        await waitForDataLoad(this.page);
    }

    /**
     * Close the resolution dialog
     */
    async closeResolutionDialog(): Promise<void> {
        await this.dialogCancelButton.click();
    }

    /**
     * Expand the changes preview for an edit request
     */
    async expandChanges(index: number): Promise<void> {
        const card = this.getCard(index);
        const expandBtn = card.locator('button:has(.lucide-chevron-down)');
        if (await expandBtn.isVisible()) {
            await expandBtn.click();
        }
    }

    /**
     * Find a card by resource name
     */
    async findCardByResourceName(resourceName: string): Promise<number> {
        const count = await this.getApprovalCount();
        for (let i = 0; i < count; i++) {
            const name = await this.getResourceName(i);
            if (name.includes(resourceName)) {
                return i;
            }
        }
        return -1;
    }

    /**
     * Find a card by deterministic reason text.
     */
    async findCardByReason(reason: string): Promise<number> {
        const count = await this.getApprovalCount();
        for (let i = 0; i < count; i++) {
            const cardText = await this.getCard(i).textContent() ?? '';
            if (cardText.includes(reason)) {
                return i;
            }
        }
        return -1;
    }

    // ─────────────────────────────────────────────────────────────
    // Assertions
    // ─────────────────────────────────────────────────────────────

    async expectPageVisible(): Promise<void> {
        await expect(this.pageTitle).toBeVisible();
    }

    async expectEmptyState(): Promise<void> {
        await expect(this.emptyState).toBeVisible();
    }

    async expectCardsLoaded(minCards = 1): Promise<void> {
        await this.waitForApprovalsReady();
        await expect(this.approvalCards.first()).toBeVisible();
        const count = await this.approvalCards.count();
        expect(count).toBeGreaterThanOrEqual(minCards);
    }

    async expectStatus(index: number, status: string): Promise<void> {
        const actualStatus = await this.getStatus(index);
        expect(actualStatus).toBe(status.toLowerCase());
    }
}
