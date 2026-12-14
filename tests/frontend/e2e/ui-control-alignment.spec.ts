import type { Locator, Page } from '@playwright/test';

import { expect, test } from './fixtures/auth.fixture';
import { getApiBaseUrl, getDemoToken } from './helpers/api-auth';
import { waitForDataLoad } from './helpers/wait';

/**
 * #186 (UIC-08 / UIC-09) rendered geometry, measured in the real app shell:
 * - the four Activity Log filters (search, action, from date, to date) share one top and one
 *   bottom edge, and the search icon is centred on its input, in English and Czech at the
 *   supported 1280 and 1440 desktop widths;
 * - the ordinary Edit action has the same rendered treatment on every entity detail header
 *   that offers one (Risk, Control, KRI, Asset, Process, Threat, Vendor).
 */

type Locale = 'cs' | 'en';

const VIEWPORTS = [
    { width: 1280, height: 720 },
    { width: 1440, height: 900 },
] as const;

const ACTION_LABEL: Record<Locale, string> = { en: 'Action', cs: 'Akce' };

async function setLocale(page: Page, locale: Locale): Promise<void> {
    await page.unroute('**/api/v1/preferences');
    await page.route('**/api/v1/preferences', async (route, request) => {
        if (request.method() !== 'GET') {
            await route.continue();
            return;
        }
        await route.fulfill({
            status: 200,
            contentType: 'application/json',
            body: JSON.stringify({ theme: 'riskhub', language: locale }),
        });
    });
    await page.evaluate((language) => localStorage.setItem('riskhub-language', language), locale);
}

async function box(locator: Locator, label: string): Promise<{ x: number; y: number; width: number; height: number }> {
    await expect(locator, `${label} visible`).toBeVisible();
    const bounds = await locator.boundingBox();
    expect(bounds, `${label} bounds`).not.toBeNull();
    return bounds!;
}

test.describe('Activity Log filter row geometry (#186)', () => {
    test('aligns search, action and both date controls on one top and bottom edge', async ({ riskManagerPage: page }) => {
        test.setTimeout(180_000);
        for (const locale of ['en', 'cs'] as const) {
            await setLocale(page, locale);
            for (const viewport of VIEWPORTS) {
                const label = `${locale} ${viewport.width}x${viewport.height}`;
                await page.setViewportSize(viewport);
                await page.goto('/activity-log');
                await waitForDataLoad(page, 30_000);

                const search = page.getByTestId('activity-log-search-input');
                const action = page.getByRole('combobox', { name: ACTION_LABEL[locale], exact: true });
                const from = page.locator('#activity-log-date-from');
                const to = page.locator('#activity-log-date-to');
                const boxes = [
                    await box(search, `${label} search`),
                    await box(action, `${label} action`),
                    await box(from, `${label} from date`),
                    await box(to, `${label} to date`),
                ];

                const tops = boxes.map((bounds) => bounds.y);
                const bottoms = boxes.map((bounds) => bounds.y + bounds.height);
                expect(Math.max(...tops) - Math.min(...tops), `${label} shared top edge (${tops.join(', ')})`).toBeLessThanOrEqual(1);
                expect(Math.max(...bottoms) - Math.min(...bottoms), `${label} shared bottom edge (${bottoms.join(', ')})`).toBeLessThanOrEqual(1);
                for (const [index, bounds] of boxes.entries()) {
                    expect(Math.abs(bounds.height - 40), `${label} control ${index} is the 40px default`).toBeLessThanOrEqual(1);
                }

                // The search icon is anchored to the input-height frame, not to the labelled field.
                const icon = search.locator('xpath=preceding-sibling::*[local-name()="svg"][1]');
                const iconBox = await box(icon, `${label} search icon`);
                const iconCenter = iconBox.y + iconBox.height / 2;
                const inputCenter = boxes[0].y + boxes[0].height / 2;
                expect(Math.abs(iconCenter - inputCenter), `${label} search icon centred on the input`).toBeLessThanOrEqual(1);

                const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
                expect(overflow, `${label} no document-level horizontal overflow`).toBeLessThanOrEqual(0);
            }
        }
    });
});

const DETAIL_CASES = [
    { collection: 'risks', edit: 'Edit Risk' },
    { collection: 'controls', edit: 'Edit Control' },
    { collection: 'kris', edit: 'Edit KRI' },
    { collection: 'assets', edit: 'Edit Asset' },
    { collection: 'processes', edit: 'Edit Process' },
    { collection: 'threats', edit: 'Edit Threat' },
    { collection: 'vendors', edit: 'Edit Vendor' },
] as const;

interface EditableRecord {
    id: number;
    is_archived?: boolean;
    pending_change?: unknown;
    ownership_status?: string | null;
    stewardship_status?: string | null;
    capabilities?: { can_update?: boolean; business_edit_blocked?: boolean } | null;
}

/** The first record the risk manager may edit directly (no pending change or governance hold). */
async function firstEditableId(collection: string, token: string): Promise<number> {
    const headers = { Authorization: `Bearer ${token}` };
    const apiBase = getApiBaseUrl();
    const list = await fetch(`${apiBase}/api/v1/${collection}?limit=25`, { headers });
    expect(list.ok, `${collection} list`).toBe(true);
    const body = await list.json() as { items: Array<{ id: number }> };
    for (const item of body.items) {
        const detail = await fetch(`${apiBase}/api/v1/${collection}/${item.id}`, { headers });
        if (!detail.ok) continue;
        const record = await detail.json() as EditableRecord;
        if (
            record.capabilities?.can_update === true
            && !record.is_archived
            && !record.pending_change
            && !record.capabilities.business_edit_blocked
            && record.ownership_status !== 'pending_governance'
            && record.stewardship_status !== 'pending_governance'
        ) {
            return record.id;
        }
    }
    throw new Error(`No directly editable ${collection} record for the risk manager`);
}

test.describe('detail header Edit action (#186)', () => {
    test('renders the same labelled outline Edit button with the Pencil icon on every detail page', async ({ riskManagerPage: page }) => {
        test.setTimeout(180_000);
        await setLocale(page, 'en');
        await page.setViewportSize({ width: 1440, height: 900 });
        const token = await getDemoToken({ email: 'risk.manager@riskhub.local' });

        const treatments: Record<string, string> = {};
        for (const { collection, edit: name } of DETAIL_CASES) {
            const id = await firstEditableId(collection, token);
            await page.goto(`/${collection}/${id}`);
            await waitForDataLoad(page, 30_000);
            const header = page.locator('header').filter({ has: page.locator('h1') }).first();
            const edit = header.getByRole('button', { name, exact: true });
            await expect(edit, `${collection} Edit action`).toBeVisible();
            await expect(edit, `${collection} visible label`).toHaveText(name);
            await expect(edit.locator('svg.lucide-pencil'), `${collection} Pencil icon`).toHaveCount(1);
            await page.mouse.move(0, 0);

            const treatment = await edit.evaluate((element) => {
                const style = getComputedStyle(element);
                const icon = element.querySelector('svg')!.getBoundingClientRect();
                const bounds = element.getBoundingClientRect();
                return JSON.stringify({
                    height: Math.round(bounds.height),
                    radius: style.borderTopLeftRadius,
                    background: style.backgroundColor,
                    color: style.color,
                    border: `${style.borderTopWidth} ${style.borderTopStyle} ${style.borderTopColor}`,
                    font: `${style.fontSize} ${style.fontWeight}`,
                    padding: `${style.paddingLeft} ${style.paddingRight}`,
                    icon: `${Math.round(icon.width)}x${Math.round(icon.height)}`,
                });
            });
            treatments[collection] = treatment;
        }

        const distinct = new Set(Object.values(treatments));
        expect(distinct.size, `one Edit treatment across detail pages: ${JSON.stringify(treatments, null, 2)}`).toBe(1);
        const [only] = [...distinct];
        const parsed = JSON.parse(only) as { height: number; radius: string; background: string };
        expect(parsed.height).toBe(40);
        expect(parsed.radius).toBe('12px');
        // Outline, not a filled accent CTA.
        expect(parsed.background).toBe('rgba(0, 0, 0, 0)');
    });
});
