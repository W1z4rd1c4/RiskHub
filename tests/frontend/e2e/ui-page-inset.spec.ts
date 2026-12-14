import type { Page } from '@playwright/test';

import { expect, test } from './fixtures/auth.fixture';
import { getApiBaseUrl, getDemoToken } from './helpers/api-auth';
import { waitForDataLoad } from './helpers/wait';

/**
 * #181 criterion 2 (UIC-04a): the app shell's `<main>` is the one owner of ordinary page outer
 * spacing. KRI detail and Approvals (the two pages that used to add their own `p-8` on top of the
 * shell gutter) start their page header exactly at the shell's content edge, like a reference
 * register page, at the smallest and a large supported desktop width.
 */

const VIEWPORTS = [
    { width: 1024, height: 600 },
    { width: 1440, height: 900 },
] as const;

interface Inset {
    left: number;
    top: number;
    right: number;
}

/** Offset of the page header and the page root from `<main>`'s padded content box. */
async function pageInset(page: Page): Promise<{ header: Inset; root: Inset }> {
    return page.evaluate(() => {
        const main = document.querySelector('main')!;
        const style = getComputedStyle(main);
        const mainBox = main.getBoundingClientRect();
        const content = {
            left: mainBox.left + parseFloat(style.paddingLeft),
            top: mainBox.top + parseFloat(style.paddingTop),
            right: mainBox.left + main.clientWidth - parseFloat(style.paddingRight),
        };
        const measure = (element: Element): { left: number; top: number; right: number } => {
            const box = element.getBoundingClientRect();
            return {
                left: Math.round(box.left - content.left),
                top: Math.round(box.top - content.top),
                right: Math.round(content.right - box.right),
            };
        };
        const header = Array.from(document.querySelectorAll('main header')).find((element) => element.querySelector('h1'))!;
        return { header: measure(header), root: measure(main.firstElementChild!) };
    });
}

test.describe('page outer spacing (#181)', () => {
    test('KRI detail and Approvals add no outer padding on top of the shell gutter', async ({ riskManagerPage: page }) => {
        test.setTimeout(120_000);
        const token = await getDemoToken({ email: 'risk.manager@riskhub.local' });
        const response = await fetch(`${getApiBaseUrl()}/api/v1/kris?limit=1`, {
            headers: { Authorization: `Bearer ${token}` },
        });
        expect(response.ok, 'kri list').toBe(true);
        const kris = await response.json() as { items: Array<{ id: number }> };
        const routes = { reference: '/risks', kri: `/kris/${kris.items[0].id}`, approvals: '/approvals' };

        for (const viewport of VIEWPORTS) {
            await page.setViewportSize(viewport);
            for (const [name, path] of Object.entries(routes)) {
                const label = `${name} ${viewport.width}x${viewport.height}`;
                await page.goto(path);
                await waitForDataLoad(page, 30_000);
                await expect(page.locator('main h1'), `${label} page title`).toBeVisible();
                const inset = await pageInset(page);
                expect(inset.root, `${label} page root sits on the shell content box`).toEqual({ left: 0, top: 0, right: 0 });
                expect(inset.header.left, `${label} header left inset`).toBe(0);
                expect(inset.header.right, `${label} header right inset`).toBe(0);
            }
        }
    });
});
