import type { Locator, Page } from '@playwright/test';

import { expect, test } from './fixtures/auth.fixture';
import { getApiBaseUrl, getDemoToken } from './helpers/api-auth';
import { waitForDataLoad } from './helpers/wait';

/**
 * #181 criterion 4 / #186 criteria 1–3: one action vocabulary, measured on the rendered app.
 * The same role must look and behave the same wherever it appears:
 * - primary commit: labelled `accent` (wizard Next, form Save, the workflow step's commit);
 * - leave a form: labelled `secondary` Cancel (wizard footer, vendor form, dialog footer);
 * - ordinary secondary: labelled `outline` (detail header New issue / Restore, Issue Refresh);
 * - destructive: labelled `destructive`, last in the row;
 * - compact utility: a 32px control, icon-only only with a localized accessible name.
 * Ordinary controls are 40px high with a 12px radius; every action shows a visible focus ring.
 */

interface Treatment {
    height: number;
    radius: string;
    background: string;
    color: string;
    border: string;
    font: string;
    padding: string;
}

async function setEnglish(page: Page): Promise<void> {
    await page.route('**/api/v1/preferences', async (route, request) => {
        if (request.method() !== 'GET') {
            await route.continue();
            return;
        }
        await route.fulfill({
            status: 200,
            contentType: 'application/json',
            body: JSON.stringify({ theme: 'riskhub', language: 'en' }),
        });
    });
    await page.evaluate(() => localStorage.setItem('riskhub-language', 'en'));
}

/** Rendered treatment of an action at rest (pointer parked away so hover never leaks in). */
async function treatment(page: Page, action: Locator, label: string): Promise<Treatment> {
    await expect(action, `${label} visible`).toBeVisible();
    await page.mouse.move(0, 0);
    return action.evaluate((element) => {
        const style = getComputedStyle(element);
        const bounds = element.getBoundingClientRect();
        return {
            height: Math.round(bounds.height),
            radius: style.borderTopLeftRadius,
            background: style.backgroundColor,
            color: style.color,
            border: `${style.borderTopWidth} ${style.borderTopStyle} ${style.borderTopColor}`,
            font: `${style.fontSize} ${style.fontWeight}`,
            padding: `${style.paddingLeft} ${style.paddingRight}`,
        };
    });
}

/** Keyboard focus draws the shared focus ring (a box-shadow ring or an outline). */
async function expectFocusRing(page: Page, action: Locator, label: string): Promise<void> {
    await page.keyboard.press('Shift');
    await action.focus();
    const ring = await action.evaluate((element) => {
        const style = getComputedStyle(element);
        return {
            focusVisible: element.matches(':focus-visible'),
            shadow: style.boxShadow,
            outline: `${style.outlineStyle} ${style.outlineWidth}`,
        };
    });
    expect(ring.focusVisible, `${label} keyboard focus is :focus-visible`).toBe(true);
    const hasRing = (ring.shadow !== 'none' && ring.shadow !== '') || !ring.outline.startsWith('none');
    expect(hasRing, `${label} draws a focus ring (${JSON.stringify(ring)})`).toBe(true);
}

/** The dialog surface animates in with a scale; measure only once it rests at its final size. */
async function waitForSettled(surface: Locator): Promise<void> {
    await expect
        .poll(() => surface.evaluate((element) => getComputedStyle(element).transform))
        .toMatch(/^(none|matrix\(1, 0, 0, 1, 0, 0\))$/);
}

function expectSame(treatments: Record<string, Treatment>, role: string): Treatment {
    const distinct = new Set(Object.values(treatments).map((value) => JSON.stringify(value)));
    expect(distinct.size, `one ${role} treatment: ${JSON.stringify(treatments, null, 2)}`).toBe(1);
    return Object.values(treatments)[0];
}

async function firstId(collection: string, token: string, archived: boolean): Promise<number> {
    const headers = { Authorization: `Bearer ${token}` };
    const response = await fetch(`${getApiBaseUrl()}/api/v1/${collection}?limit=100&include_archived=true`, { headers });
    expect(response.ok, `${collection} list`).toBe(true);
    const body = await response.json() as { items: Array<{ id: number; is_archived?: boolean }> };
    const match = body.items.find((item) => Boolean(item.is_archived) === archived);
    if (!match) throw new Error(`No ${archived ? 'archived' : 'active'} ${collection} record`);
    return match.id;
}

async function issueIdWithStatus(status: string, token: string): Promise<number> {
    const response = await fetch(`${getApiBaseUrl()}/api/v1/issues?limit=100`, {
        headers: { Authorization: `Bearer ${token}` },
    });
    expect(response.ok, 'issues list').toBe(true);
    const body = await response.json() as { items: Array<{ id: number; status: string }> };
    const match = body.items.find((item) => item.status === status);
    if (!match) throw new Error(`No ${status} issue in the E2E seed`);
    return match.id;
}

test.describe('action vocabulary (#181 / #186)', () => {
    test.beforeEach(async ({ riskManagerPage: page }) => {
        await setEnglish(page);
        await page.setViewportSize({ width: 1280, height: 720 });
    });

    test('form Cancel and the primary commit look the same in the Control wizard, Vendor form and a dialog footer', async ({ riskManagerPage: page }) => {
        test.setTimeout(120_000);
        const token = await getDemoToken({ email: 'risk.manager@riskhub.local' });
        const cancels: Record<string, Treatment> = {};
        const commits: Record<string, Treatment> = {};

        await page.goto('/controls/new');
        await waitForDataLoad(page, 30_000);
        const wizardCancel = page.getByRole('button', { name: 'Cancel', exact: true });
        const wizardNext = page.getByTestId('control-form-next-button');
        await expect(wizardNext).toHaveAccessibleName('Next');
        cancels.controlWizard = await treatment(page, wizardCancel, 'Control wizard Cancel');
        commits.controlWizard = await treatment(page, wizardNext, 'Control wizard Next');
        await expectFocusRing(page, wizardNext, 'Control wizard Next');

        await page.goto('/vendors/new');
        await waitForDataLoad(page, 30_000);
        const vendorCancel = page.getByRole('button', { name: 'Cancel', exact: true });
        const vendorSave = page.locator('form button[type="submit"]');
        await expect(vendorSave).toHaveAccessibleName(/^(Create|Save|Submit for approval)$/);
        cancels.vendorForm = await treatment(page, vendorCancel, 'Vendor form Cancel');
        commits.vendorForm = await treatment(page, vendorSave, 'Vendor form submit');
        await expectFocusRing(page, vendorCancel, 'Vendor form Cancel');

        // A dialog footer: the ordinary Archive confirmation on an active vendor.
        const vendorId = await firstId('vendors', token, false);
        await page.goto(`/vendors/${vendorId}`);
        await waitForDataLoad(page, 30_000);
        await page.getByRole('button', { name: 'Archive', exact: true }).click();
        const dialog = page.getByRole('alertdialog');
        await expect(dialog).toBeVisible();
        await waitForSettled(dialog);
        cancels.dialogFooter = await treatment(page, dialog.getByRole('button', { name: 'Cancel', exact: true }), 'dialog Cancel');

        // Compact utility: the dialog close is a named 32px icon-only control.
        const close = dialog.getByRole('button', { name: 'Close', exact: true });
        const closeTreatment = await treatment(page, close, 'dialog Close');
        expect(closeTreatment.height, 'compact utility is the named 32px size').toBe(32);
        await expect(close).toHaveText('');

        const cancel = expectSame(cancels, 'form Cancel');
        const commit = expectSame(commits, 'primary commit');
        expect(cancel.height).toBe(40);
        expect(cancel.radius).toBe('12px');
        expect(commit.height).toBe(40);
        expect(commit.background, 'Cancel is not drawn as the primary commit').not.toBe(cancel.background);
    });

    test('detail header New issue, Restore and Archive are labelled and match across Control and Vendor', async ({ riskManagerPage: page }) => {
        test.setTimeout(120_000);
        const token = await getDemoToken({ email: 'risk.manager@riskhub.local' });
        const newIssue: Record<string, Treatment> = {};
        const restore: Record<string, Treatment> = {};
        const archive: Record<string, Treatment> = {};
        const cases = [
            { collection: 'controls', label: 'Control' },
            { collection: 'vendors', label: 'Vendor' },
        ] as const;

        for (const { collection, label } of cases) {
            await page.goto(`/${collection}/${await firstId(collection, token, false)}`);
            await waitForDataLoad(page, 30_000);
            const header = page.locator('header').filter({ has: page.locator('h1') }).first();
            const archiveAction = header.getByRole('button', { name: 'Archive', exact: true });
            await expect(archiveAction, `${label} Archive has a visible label`).toHaveText('Archive');
            archive[label] = await treatment(page, archiveAction, `${label} Archive`);
            // The destructive action is the last action of the row.
            await expect(header.getByRole('button').last(), `${label} Archive is last`).toHaveAccessibleName('Archive');
            const issueAction = header.getByRole('button', { name: /^new issue$/i });
            newIssue[label] = await treatment(page, issueAction, `${label} New issue`);
            await expectFocusRing(page, archiveAction, `${label} Archive`);

            await page.goto(`/${collection}/${await firstId(collection, token, true)}`);
            await waitForDataLoad(page, 30_000);
            const archivedHeader = page.locator('header').filter({ has: page.locator('h1') }).first();
            const restoreAction = archivedHeader.getByRole('button', { name: 'Unarchive', exact: true });
            await expect(restoreAction, `${label} Restore has a visible label`).toHaveText('Unarchive');
            restore[label] = await treatment(page, restoreAction, `${label} Restore`);
        }

        const archiveTreatment = expectSame(archive, 'detail Archive');
        const restoreTreatment = expectSame(restore, 'detail Restore');
        const newIssueTreatment = expectSame(newIssue, 'detail New issue');
        expect(archiveTreatment.height).toBe(40);
        expect(restoreTreatment.height).toBe(40);
        // Restore and New issue are both ordinary `outline` secondaries.
        expect(restoreTreatment).toEqual(newIssueTreatment);
        expect(restoreTreatment.background).toBe('rgba(0, 0, 0, 0)');
    });

    test('each Issue workflow action row offers at most one primary commit and otherwise outline secondaries', async ({ riskManagerPage: page }) => {
        test.setTimeout(120_000);
        const token = await getDemoToken({ email: 'risk.manager@riskhub.local' });

        // References: the wizard Next is the primary commit; the Issue header Refresh is an outline secondary.
        await page.goto('/controls/new');
        await waitForDataLoad(page, 30_000);
        const primary = await treatment(page, page.getByTestId('control-form-next-button'), 'reference primary');

        for (const status of ['open', 'in_progress', 'ready_for_validation']) {
            await page.goto(`/issues/${await issueIdWithStatus(status, token)}`);
            await waitForDataLoad(page, 30_000);
            await page.getByRole('tab', { name: 'Workflow', exact: true }).click();
            const outline = await treatment(
                page,
                page.getByRole('button', { name: 'Refresh', exact: true }).first(),
                `${status} Refresh`,
            );
            const cards = page.locator('[data-testid^="workflow-"][data-testid$="-card"]');
            await expect(cards.first(), `${status} workflow cards`).toBeVisible();
            let actionCount = 0;
            for (const card of await cards.all()) {
                const testId = await card.getAttribute('data-testid');
                const actions = card.locator('button:not([role="combobox"]):not([aria-haspopup])').filter({ hasText: /\S/ });
                let primaries = 0;
                for (const action of await actions.all()) {
                    const name = (await action.textContent())?.trim() ?? '';
                    const value = await treatment(page, action, `${status} ${testId} ${name}`);
                    actionCount += 1;
                    if (JSON.stringify(value) === JSON.stringify(primary)) {
                        primaries += 1;
                    } else {
                        expect(value, `${status} ${testId} "${name}" is an outline secondary`).toEqual(outline);
                    }
                }
                expect(primaries, `${status} ${testId} has at most one primary commit`).toBeLessThanOrEqual(1);
            }
            expect(actionCount, `${status} renders workflow actions`).toBeGreaterThan(0);
        }
    });
});
