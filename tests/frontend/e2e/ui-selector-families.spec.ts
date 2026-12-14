import type { Locator, Page } from '@playwright/test';

import { expect, test } from './fixtures/auth.fixture';
import { getApiBaseUrl, getDemoToken } from './helpers/api-auth';
import { waitForDataLoad } from './helpers/wait';

/**
 * #187 (UIC-10): exactly two selector families, checked on real routes.
 * - Content tabs (`role="tablist"`): one recipe on Issue detail and the Admin console — same
 *   type, padding, divider and selected treatment; ArrowLeft/ArrowRight/Home/End move and select;
 *   the selected tab follows the URL through Back/Forward.
 * - Segmented view controls (`role="group"` of `aria-pressed` buttons): the Dashboard risk-level
 *   filter uses the shared segmented treatment of the Activity Log view switch.
 * - In both families hover never looks selected, the selected option keeps its look under hover,
 *   and keyboard focus is distinct from both.
 */

interface Look {
    height: number;
    font: string;
    padding: string;
    color: string;
    background: string;
    underline: string;
    shadow: string;
}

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

async function look(element: Locator): Promise<Look> {
    return element.evaluate((node) => {
        const style = getComputedStyle(node);
        return {
            height: Math.round(node.getBoundingClientRect().height),
            font: `${style.fontSize} ${style.fontWeight}`,
            padding: `${style.paddingTop} ${style.paddingRight} ${style.paddingBottom} ${style.paddingLeft}`,
            color: style.color,
            background: style.backgroundColor,
            underline: `${style.borderBottomWidth} ${style.borderBottomColor}`,
            shadow: style.boxShadow,
        };
    });
}

/**
 * Read a state once its colour/shadow transitions (`duration-base`) have finished:
 * wait for the element's running animations, then poll until two consecutive
 * samples agree.
 */
async function settledLook(element: Locator): Promise<Look> {
    let previous = '';
    let stable = 0;
    await expect.poll(async () => {
        await element.evaluate((node) => Promise.all(
            node.getAnimations().map((animation) => animation.finished.catch(() => undefined)),
        ));
        const current = JSON.stringify(await look(element));
        stable = current === previous ? stable + 1 : 0;
        previous = current;
        return stable;
    }, { intervals: [50, 50, 100, 100], message: 'state look settles', timeout: 5_000 }).toBeGreaterThanOrEqual(1);
    return JSON.parse(previous) as Look;
}

/** Resting, hovered, keyboard-focused, selected and selected-while-hovered looks of one family's options. */
async function stateLooks(page: Page, selected: Locator, other: Locator) {
    await page.mouse.move(0, 0);
    await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    const rest = await settledLook(other);
    const picked = await settledLook(selected);
    await other.hover();
    const hover = await settledLook(other);
    await selected.hover();
    const pickedHover = await settledLook(selected);
    await page.mouse.move(0, 0);
    await page.keyboard.press('Shift');
    await other.focus();
    const focus = await settledLook(other);
    await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    return { rest, picked, hover, pickedHover, focus };
}

function expectDistinctStates(states: Awaited<ReturnType<typeof stateLooks>>, label: string): void {
    const paint = (value: Look) => `${value.color} ${value.background} ${value.underline}`;
    expect(paint(states.hover), `${label}: hover is not the selected look`).not.toBe(paint(states.picked));
    expect(states.focus.shadow, `${label}: keyboard focus draws a ring`).not.toBe('none');
    expect(states.focus.shadow, `${label}: focus is distinct from hover`).not.toBe(states.hover.shadow);
    expect(states.focus.shadow, `${label}: focus is distinct from selected`).not.toBe(states.picked.shadow);
    // Hovering the selected option never trades the selected treatment for the hover tint.
    expect(states.pickedHover.color, `${label}: selected text survives hover`).toBe(states.picked.color);
    expect(states.pickedHover.underline, `${label}: selected underline survives hover`).toBe(states.picked.underline);
}

async function openIssueId(): Promise<number> {
    const token = await getDemoToken({ email: 'risk.manager@riskhub.local' });
    const response = await fetch(`${getApiBaseUrl()}/api/v1/issues?limit=25`, {
        headers: { Authorization: `Bearer ${token}` },
    });
    expect(response.ok, 'issues list').toBe(true);
    const body = await response.json() as { items: Array<{ id: number; status: string }> };
    return body.items.find((item) => item.status !== 'closed')!.id;
}

/** Keyboard + URL continuity on one tab set: arrows/Home/End select, Back/Forward restore. */
async function exerciseTabs(page: Page, tablist: Locator, label: string): Promise<void> {
    const tabs = tablist.getByRole('tab');
    const count = await tabs.count();
    expect(count, `${label} has several tabs`).toBeGreaterThan(2);
    const first = tabs.first();
    const second = tabs.nth(1);
    const last = tabs.last();

    await expect(first, `${label} first tab selected`).toHaveAttribute('aria-selected', 'true');
    const startUrl = page.url();
    await first.focus();
    await page.keyboard.press('ArrowRight');
    await expect(second, `${label} ArrowRight selects the next tab`).toHaveAttribute('aria-selected', 'true');
    await expect(second).toBeFocused();
    const secondUrl = page.url();
    expect(secondUrl, `${label} the selected tab is in the URL`).not.toBe(startUrl);
    await expect(page.getByRole('tabpanel'), `${label} one visible panel`).toHaveCount(1);
    await expect(page.getByRole('tabpanel')).toHaveAttribute('aria-labelledby', (await second.getAttribute('id'))!);

    await page.keyboard.press('End');
    await expect(last, `${label} End selects the last tab`).toHaveAttribute('aria-selected', 'true');
    await page.keyboard.press('Home');
    await expect(first, `${label} Home selects the first tab`).toHaveAttribute('aria-selected', 'true');
    await page.keyboard.press('ArrowLeft');
    await expect(last, `${label} ArrowLeft wraps to the last tab`).toHaveAttribute('aria-selected', 'true');

    await page.goBack();
    await expect(first, `${label} Back restores the previous tab`).toHaveAttribute('aria-selected', 'true');
    await page.goBack();
    await page.goBack();
    await expect(second, `${label} Back walks the tab history`).toHaveAttribute('aria-selected', 'true');
    expect(page.url()).toBe(secondUrl);
    await page.goForward();
    await expect(last, `${label} Forward re-applies the next tab`).toHaveAttribute('aria-selected', 'true');
    await page.goto(secondUrl);
    await expect(second, `${label} a direct link opens its tab`).toHaveAttribute('aria-selected', 'true');
}

test.describe('selector families (#187)', () => {
    test('content tabs share one recipe and keep keyboard and URL behaviour on Issue detail and the Admin console', async ({ riskManagerPage, adminPage }) => {
        test.setTimeout(150_000);
        const looks: Record<string, Awaited<ReturnType<typeof stateLooks>>> = {};
        let page = riskManagerPage;
        await setEnglish(page);
        await page.setViewportSize({ width: 1280, height: 720 });

        await page.goto(`/issues/${await openIssueId()}`);
        await waitForDataLoad(page, 30_000);
        const detailTabs = page.getByRole('tablist').first();
        looks.detail = await stateLooks(page, detailTabs.getByRole('tab').first(), detailTabs.getByRole('tab').nth(1));
        await exerciseTabs(page, detailTabs, 'Issue detail');

        page = adminPage;
        await setEnglish(page);
        await page.setViewportSize({ width: 1280, height: 720 });
        await page.goto('/admin');
        await waitForDataLoad(page, 30_000);
        const adminTabs = page.getByRole('tablist').first();
        looks.admin = await stateLooks(page, adminTabs.getByRole('tab').first(), adminTabs.getByRole('tab').nth(1));
        await exerciseTabs(page, adminTabs, 'Admin console');

        for (const [family, states] of Object.entries(looks)) expectDistinctStates(states, `${family} tabs`);
        expect(looks.admin.rest, 'Admin and detail unselected tabs share one recipe').toEqual(looks.detail.rest);
        expect(looks.admin.picked, 'Admin and detail selected tabs share one recipe').toEqual(looks.detail.picked);
        expect(looks.admin.hover, 'Admin and detail hovered tabs share one recipe').toEqual(looks.detail.hover);
        // Selection is not colour-only: the selected tab carries the underline bar.
        expect(looks.detail.picked.underline).not.toBe(looks.detail.rest.underline);
    });

    test('the Dashboard risk-level filter is a segmented control with the shared segmented look', async ({ croPage: page }) => {
        test.setTimeout(120_000);
        await setEnglish(page);
        await page.setViewportSize({ width: 1280, height: 720 });

        await page.goto('/activity-log');
        await waitForDataLoad(page, 30_000);
        const reference = page.getByRole('group').filter({ has: page.locator('button[aria-pressed]') }).first();
        const referencePressed = reference.locator('button[aria-pressed="true"]');
        const referenceOther = reference.locator('button[aria-pressed="false"]').first();
        const referenceLooks = await stateLooks(page, referencePressed, referenceOther);
        const referenceTrack = await look(reference);

        await page.goto('/');
        await waitForDataLoad(page, 30_000);
        await page.getByRole('button', { name: /^Filters/ }).click();
        const levels = page.getByRole('group', { name: 'Risk Level' });
        await expect(levels).toBeVisible();
        const all = levels.getByRole('button', { name: 'All', exact: true });
        const critical = levels.getByRole('button', { name: 'Critical', exact: true });
        await expect(all).toHaveAttribute('aria-pressed', 'true');

        // Arrow keys move focus between options without changing the filter; Enter/Space select.
        await all.focus();
        await page.keyboard.press('ArrowRight');
        await expect(critical).toBeFocused();
        await expect(all).toHaveAttribute('aria-pressed', 'true');
        await page.keyboard.press('End');
        await expect(levels.getByRole('button').last()).toBeFocused();
        await page.keyboard.press('Home');
        await expect(all).toBeFocused();
        await critical.focus();
        await page.keyboard.press('Enter');
        // Applying a filter reloads the dashboard, which collapses the filter panel; reopen it.
        const filtersToggle = page.getByRole('button', { name: /^Filters/ });
        await expect(page.getByText('Risk Level: Critical')).toBeVisible();
        if ((await filtersToggle.getAttribute('aria-expanded')) !== 'true') await filtersToggle.click();
        await expect(critical).toHaveAttribute('aria-pressed', 'true');
        await expect(all).toHaveAttribute('aria-pressed', 'false');
        await page.getByRole('button', { name: 'Remove Risk Level: Critical filter' }).click();
        await expect(page.getByText('Risk Level: Critical')).toBeHidden();
        await waitForDataLoad(page, 30_000);
        if ((await filtersToggle.getAttribute('aria-expanded')) !== 'true') await filtersToggle.click();
        await expect(all).toHaveAttribute('aria-pressed', 'true');

        const levelLooks = await stateLooks(page, all, critical);
        expectDistinctStates(levelLooks, 'risk-level filter');
        expectDistinctStates(referenceLooks, 'Activity Log view switch');
        // Same family: the risk-level filter draws the segmented selection, track and hover.
        expect(levelLooks.picked.background).toBe(referenceLooks.picked.background);
        expect(levelLooks.picked.color).toBe(referenceLooks.picked.color);
        expect(levelLooks.rest.background).toBe(referenceLooks.rest.background);
        expect(levelLooks.hover.background).toBe(referenceLooks.hover.background);
        expect((await look(levels)).background, 'segmented track').toBe(referenceTrack.background);
    });
});
