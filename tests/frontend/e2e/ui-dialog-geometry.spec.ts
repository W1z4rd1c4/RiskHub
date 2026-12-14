import type { Locator, Page } from '@playwright/test';

import { expect, test } from './fixtures/auth.fixture';
import { getApiBaseUrl, getDemoToken } from './helpers/api-auth';
import { waitForDataLoad } from './helpers/wait';

/**
 * #189 criteria 5–7 on a real route at the smallest supported desktop viewport (1024×600):
 * the long Edit KRI form opens at the documented `wide` purpose width (42rem), its body is the
 * one scroll region, and the header close plus the footer actions stay visible, unobstructed and
 * inside the focus trap while the body scrolls.
 */

const VIEWPORT = { width: 1024, height: 600 } as const;
/** `DialogShell size="wide"` (42rem at the 16px root size). */
const WIDE_DIALOG_PX = 672;

async function setEnglish(page: Page): Promise<void> {
    await page.route('**/api/v1/preferences', async (route, request) => {
        if (request.method() !== 'GET') {
            await route.continue();
            return;
        }
        await route.fulfill({ json: { theme: 'riskhub', language: 'en' } });
    });
    await page.evaluate(() => localStorage.setItem('riskhub-language', 'en'));
}

async function firstEditableKriId(): Promise<number> {
    const token = await getDemoToken({ email: 'risk.manager@riskhub.local' });
    const headers = { Authorization: `Bearer ${token}` };
    const list = await fetch(`${getApiBaseUrl()}/api/v1/kris?limit=25`, { headers });
    expect(list.ok, 'kri list').toBe(true);
    const body = await list.json() as { items: Array<{ id: number }> };
    for (const item of body.items) {
        const detail = await fetch(`${getApiBaseUrl()}/api/v1/kris/${item.id}`, { headers });
        if (!detail.ok) continue;
        const kri = await detail.json() as { is_archived?: boolean; pending_change?: unknown; capabilities?: { can_update?: boolean } };
        if (kri.capabilities?.can_update && !kri.is_archived && !kri.pending_change) return item.id;
    }
    throw new Error('No editable KRI for the risk manager');
}

/** Visible, inside the viewport and the top-most element at its centre (not covered). */
async function expectReachable(control: Locator, label: string): Promise<void> {
    await expect(control, `${label} visible`).toBeVisible();
    const box = (await control.boundingBox())!;
    expect(box.y, `${label} below the viewport top`).toBeGreaterThanOrEqual(0);
    expect(box.y + box.height, `${label} above the viewport bottom`).toBeLessThanOrEqual(VIEWPORT.height);
    const onTop = await control.evaluate((element) => {
        const bounds = element.getBoundingClientRect();
        const hit = document.elementFromPoint(bounds.left + bounds.width / 2, bounds.top + bounds.height / 2);
        return hit !== null && (hit === element || element.contains(hit));
    });
    expect(onTop, `${label} is not covered`).toBe(true);
}

test.describe('dialog geometry at 1024×600 (#189)', () => {
    test('a long edit dialog scrolls inside its body and keeps close and footer actions reachable', async ({ riskManagerPage: page }) => {
        test.setTimeout(120_000);
        await setEnglish(page);
        await page.setViewportSize(VIEWPORT);
        await page.goto(`/kris/${await firstEditableKriId()}`);
        await waitForDataLoad(page, 30_000);

        const opener = page.getByRole('button', { name: 'Edit KRI', exact: true });
        await opener.click();
        const dialog = page.getByRole('dialog', { name: 'Edit KRI' });
        await expect(dialog).toBeVisible();
        await expect
            .poll(() => dialog.evaluate((element) => getComputedStyle(element).transform))
            .toMatch(/^(none|matrix\(1, 0, 0, 1, 0, 0\))$/);

        const surface = (await dialog.boundingBox())!;
        expect(Math.round(surface.width), 'the long edit form uses the wide purpose width').toBe(WIDE_DIALOG_PX);
        expect(surface.y, 'surface inside the viewport').toBeGreaterThanOrEqual(0);
        expect(surface.y + surface.height, 'surface inside the viewport').toBeLessThanOrEqual(VIEWPORT.height);

        // The body is the dialog's one content scroll region: nothing scrolls around it (no outer
        // trap wrapping body or footer); any other scroller is a bounded option list inside it.
        const scrollers = await dialog.evaluate((root) => {
            const body = root.querySelector('[data-dialog-body="true"]');
            return Array.from(root.querySelectorAll<HTMLElement>('*'))
                .filter((element) => {
                    const overflowY = getComputedStyle(element).overflowY;
                    return (overflowY === 'auto' || overflowY === 'scroll') && element.scrollHeight > element.clientHeight + 1;
                })
                .map((element) => ({
                    isBody: element === body,
                    insideBody: element !== body && Boolean(body?.contains(element)),
                    wrapsBody: element !== body && Boolean(body && element.contains(body)),
                    boundedHeight: getComputedStyle(element).maxHeight !== 'none',
                }));
        });
        expect(scrollers.filter((scroller) => scroller.isBody), 'the body scrolls').toHaveLength(1);
        expect(scrollers.filter((scroller) => scroller.wrapsBody), 'no outer scroll trap around the body').toHaveLength(0);
        for (const scroller of scrollers.filter((entry) => !entry.isBody)) {
            expect(scroller, 'a nested scroller is a bounded list inside the body').toMatchObject({ insideBody: true, boundedHeight: true });
        }
        const pageScroll = await page.evaluate(() => document.documentElement.scrollHeight - document.documentElement.clientHeight);
        expect(pageScroll, 'the document does not scroll behind the dialog').toBeLessThanOrEqual(0);

        const close = dialog.getByRole('button', { name: 'Close', exact: true });
        const cancel = dialog.getByRole('button', { name: 'Cancel', exact: true });
        const save = dialog.getByRole('button', { name: 'Save', exact: true });
        await expectReachable(close, 'close button');
        await expectReachable(cancel, 'footer Cancel');
        await expectReachable(save, 'footer Save');

        // Scrolling the body to its end reveals the last field; header and footer stay put.
        const body = dialog.locator('[data-dialog-body="true"]');
        await body.evaluate((element) => element.scrollTo({ top: element.scrollHeight }));
        await expect(dialog.getByText(/Last Updated/)).toBeInViewport();
        await expectReachable(close, 'close button after scrolling');
        await expectReachable(save, 'footer Save after scrolling');

        // Focus stays trapped: Tab past the last control wraps to the first, Shift+Tab back.
        await save.focus();
        await page.keyboard.press('Tab');
        await expect(close, 'Tab from the last action wraps to the close button').toBeFocused();
        await page.keyboard.press('Shift+Tab');
        await expect(save, 'Shift+Tab from the first control wraps to the last action').toBeFocused();

        await page.keyboard.press('Escape');
        await expect(dialog).toBeHidden();
        await expect(opener).toBeFocused();
    });
});
