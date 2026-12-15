import type { Locator, Page } from '@playwright/test';

import { expect, test } from './fixtures/auth.fixture';
import { E2E_RISKS } from './fixtures/e2e-data';
import { getApiBaseUrl, getDemoToken, getKRIByMetricName, getRiskByCode } from './helpers/api-auth';
import { THEMES, LOCALES, expectPresentation, withPresentation } from './helpers/presentation';
import { renderedContrast } from './helpers/renderedContrast';
import { waitForDataLoad } from './helpers/wait';

/**
 * #189 criteria 3 and 5–9 on real routes at the smallest supported desktop viewport (1024×600):
 * - the long Edit KRI form opens at the documented `wide` purpose width (42rem), its body is the
 *   one scroll region, and the header close plus the footer actions stay visible, unobstructed and
 *   inside the focus trap while the body scrolls;
 * - the Create control wizard (`workspace`, 48rem) keeps its ownership and risk-link steps usable
 *   in Czech: no horizontal overflow, fields wide enough for their values (or titled when a value
 *   truncates), the shared DialogBody padding, and the wizard footer reachable;
 * - the Record value dialog keeps its footer reachable in Czech;
 * - #189 c8: one destructive confirm (Risk archive, reason required) is driven through its
 *   default/validation, long-content, danger, pending, error and retained-rationale states in every
 *   theme × EN/CS with the archive request held or failed by route interception (nothing is archived).
 */

const VIEWPORT = { width: 1024, height: 600 } as const;
/** `DialogShell size="wide"` (42rem at the 16px root size). */
const WIDE_DIALOG_PX = 672;
/** `DialogShell size="workspace"` (48rem). */
const WORKSPACE_DIALOG_PX = 768;
/** `DialogBody` padding (`p-6`); callers never override the body anatomy (#189 c3/c9). */
const DIALOG_BODY_PADDING = '24px';
/** Narrowest usable text field / select in a dialog form at 1024px. */
const MIN_FIELD_PX = 160;

async function setLocale(page: Page, language: 'en' | 'cs'): Promise<void> {
    await page.route('**/api/v1/preferences', async (route, request) => {
        if (request.method() !== 'GET') {
            await route.continue();
            return;
        }
        await route.fulfill({ json: { theme: 'riskhub', language } });
    });
    await page.evaluate((value) => localStorage.setItem('riskhub-language', value), language);
}

async function setEnglish(page: Page): Promise<void> {
    await setLocale(page, 'en');
}

/**
 * One wizard/dialog step is usable at 1024×600: the body does not scroll sideways, every field sits
 * inside the body at a usable width, a truncated select value is titled with its full text, the
 * body keeps the shared DialogBody padding, and `footerAction` is reachable once the body is
 * scrolled to its end.
 */
async function expectUsableStep(dialog: Locator, footerAction: Locator, label: string): Promise<void> {
    const report = await dialog.evaluate((root, minField) => {
        const body = root.querySelector<HTMLElement>('[data-dialog-body="true"]');
        if (!body) return { problems: ['no dialog body'], padding: '' };
        const problems: string[] = [];
        const bodyBox = body.getBoundingClientRect();
        if (body.scrollWidth > body.clientWidth + 1) problems.push(`body scrolls sideways ${body.scrollWidth} > ${body.clientWidth}`);
        const fields = Array.from(body.querySelectorAll<HTMLElement>('input:not([type="checkbox"]):not([type="radio"]):not([type="hidden"]), textarea, [role="combobox"]'))
            .filter((element) => element.getBoundingClientRect().width > 1);
        for (const field of fields) {
            const box = field.getBoundingClientRect();
            const name = field.getAttribute('aria-label') ?? field.id;
            if (box.left < bodyBox.left - 1 || box.right > bodyBox.right + 1) problems.push(`${name} leaves the body`);
            if (box.width < minField) problems.push(`${name} only ${Math.round(box.width)}px wide`);
            if (field.getAttribute('role') === 'combobox') {
                const value = field.querySelector('span');
                if (value && value.scrollWidth > value.clientWidth + 1 && field.getAttribute('title') !== value.textContent) {
                    problems.push(`${name} truncates "${value.textContent}" without a title`);
                }
            }
        }
        return { problems, padding: getComputedStyle(body).paddingLeft };
    }, MIN_FIELD_PX);
    expect(report.problems, `${label}: usable fields`).toEqual([]);
    expect(report.padding, `${label}: shared DialogBody padding`).toBe(DIALOG_BODY_PADDING);
    const body = dialog.locator('[data-dialog-body="true"]');
    await body.evaluate((element) => element.scrollTo({ top: element.scrollHeight }));
    await expectReachable(footerAction, `${label}: footer action`);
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

/** The opening scale affects bounding boxes even when the form has finished loading. */
async function waitForDialogEntrance(dialog: Locator): Promise<void> {
    await expect
        .poll(() => dialog.evaluate((element) => getComputedStyle(element).transform))
        .toMatch(/^(none|matrix\(1, 0, 0, 1, 0, 0\))$/);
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
        await waitForDialogEntrance(dialog);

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
    test('the Create control wizard keeps its ownership and risk-link steps usable in Czech', async ({ riskManagerPage: page }) => {
        test.setTimeout(150_000);
        await setLocale(page, 'cs');
        await page.setViewportSize(VIEWPORT);
        const risk = await getRiskByCode(E2E_RISKS.PRIORITY_PRIVILEGED_APPROVAL.code);
        expect(risk?.id, 'risk fixture').toBeTruthy();
        await page.goto(`/risks/${risk!.id}`);
        await waitForDataLoad(page, 30_000);
        await expect(page.locator('html')).toHaveAttribute('lang', /^cs/);

        await page.getByTitle('Vytvořit novou kontrolu', { exact: true }).click();
        const dialog = page.getByRole('dialog', { name: 'Vytvořit kontrolu' });
        await expect(dialog).toBeVisible();
        await expect(dialog.getByTestId('control-form-lookups-ready')).toBeAttached({ timeout: 30_000 });
        await waitForDialogEntrance(dialog);
        expect(Math.round((await dialog.boundingBox())!.width), 'workspace purpose width').toBe(WORKSPACE_DIALOG_PX);
        const next = dialog.getByTestId('control-form-next-button');

        await dialog.getByLabel('Název kontroly').fill('E2E dialog geometry control');
        await dialog.getByLabel('Popis').fill('Created only to measure the wizard steps.');
        await next.click();

        // Ownership step (md:grid-cols-2 inside the 48rem workspace).
        await expect(dialog.getByLabel('Pozice vlastníka')).toBeVisible();
        await expectUsableStep(dialog, next, 'ownership step');
        // The department select is the step's first combobox; option 0 is the empty choice.
        await dialog.getByRole('combobox').first().click();
        await page.getByRole('option').nth(1).click();
        await dialog.getByLabel('Pozice vlastníka').fill('Head of control testing');
        const ownerSearch = dialog.getByRole('textbox', { name: 'Hledat vlastníky...' });
        await ownerSearch.locator('xpath=ancestor::div[contains(@class, "space-y-2")][1]').getByRole('button').first().click();
        await next.click();

        await dialog.getByLabel('Zdroj dat').fill('Core system extract');
        await dialog.getByLabel('Odkaz na metodiku').fill('METH-1');
        await next.click();
        await expect(next).toBeVisible();
        await next.click();

        // Risk-link step (md:grid-cols-3 effectiveness / notes row): the submit is the footer action.
        const submit = dialog.getByTestId('control-form-submit-button');
        await expect(submit).toBeVisible();
        await expectUsableStep(dialog, submit, 'risk-link step');
        await expectReachable(dialog.getByRole('button', { name: 'Zavřít', exact: true }), 'close button');
    });

    test('the Record value dialog keeps its footer reachable in Czech', async ({ riskManagerPage: page }) => {
        test.setTimeout(90_000);
        await setLocale(page, 'cs');
        await page.setViewportSize(VIEWPORT);
        const kri = await getKRIByMetricName('E2E-KRI-004 Fraud Detection Rate');
        expect(kri?.id, 'KRI fixture').toBeTruthy();
        await page.goto(`/kris/${kri!.id}`);
        await waitForDataLoad(page, 30_000);
        await page.getByRole('button', { name: 'Zaznamenat hodnotu', exact: true }).click();
        const dialog = page.getByRole('dialog', { name: 'Zaznamenat hodnotu' });
        await expect(dialog).toBeVisible();
        await waitForDialogEntrance(dialog);
        const footer = dialog.getByRole('button', { name: 'Zrušit', exact: true });
        await expectUsableStep(dialog, footer, 'record value');
        await expectReachable(dialog.getByRole('button', { name: 'Zavřít', exact: true }), 'close button');
    });
    test('a destructive confirm keeps every state readable in every theme and language (#189 c8)', async ({ croPage: page }) => {
        test.setTimeout(240_000);
        await page.setViewportSize(VIEWPORT);
        const risk = await getRiskByCode(E2E_RISKS.PRIORITY_PRIVILEGED_APPROVAL.code);
        expect(risk?.id, 'risk fixture').toBeTruthy();
        const longReason = Array.from({ length: 60 }, (_, index) => `Retired control evidence item ${index + 1}.`).join(' ');

        for (const theme of THEMES) {
            for (const locale of LOCALES) {
                const label = `${theme} ${locale}`;
                await withPresentation(page, { theme, locale });
                await page.goto(`/risks/${risk!.id}`);
                await waitForDataLoad(page, 30_000);
                await expectPresentation(page, { theme, locale });

                await page.getByRole('button', { name: locale === 'en' ? 'Archive' : 'Archivovat', exact: true }).click();
                const dialog = page.getByRole('alertdialog');
                await expect(dialog, `${label}: confirm opens`).toBeVisible();
                await waitForDialogEntrance(dialog);
                const reason = dialog.locator('textarea');
                const confirm = dialog.locator('button[type="submit"]');
                const cancel = dialog.getByRole('button', { name: locale === 'en' ? 'Cancel' : 'Zrušit', exact: true });

                // Default + validation: the required rationale gates the destructive commit.
                await expect(reason, `${label}: rationale is required`).toHaveAttribute('aria-required', 'true');
                await expect(confirm, `${label}: commit waits for a rationale`).toBeDisabled();
                await reason.fill('   ');
                await expect(confirm, `${label}: whitespace is not a rationale`).toBeDisabled();

                // Long content: the dialog stays inside the viewport and the footer reachable.
                await reason.fill(longReason);
                await expectUsableStep(dialog, confirm, `${label} long rationale`);
                await expectReachable(cancel, `${label} long rationale: Cancel`);

                // Danger: the commit is the destructive role with a readable label.
                const destructive = await page.evaluate(() => {
                    const probe = document.createElement('span');
                    probe.style.backgroundColor = 'hsl(var(--destructive))';
                    document.body.append(probe);
                    const color = getComputedStyle(probe).backgroundColor;
                    probe.remove();
                    return color;
                });
                await expect(confirm).toBeEnabled();
                await expect.poll(() => confirm.evaluate((element) => getComputedStyle(element).backgroundColor), {
                    message: `${label}: destructive commit`,
                }).toBe(destructive);
                expect(await renderedContrast(confirm), `${label}: commit label contrast`).toBeGreaterThanOrEqual(4.5);

                // Pending: the held request keeps the dialog open, busy and un-closable.
                let release: (status: number) => void = () => undefined;
                const held = new Promise<number>((resolve) => { release = resolve; });
                await page.route(`**/api/v1/risks/${risk!.id}?*`, async (route, request) => {
                    if (request.method() !== 'DELETE') {
                        await route.fallback();
                        return;
                    }
                    const status = await held;
                    await route.fulfill({ status, json: { detail: 'E2E held archive failure' } });
                });
                const idleLabel = (await confirm.textContent())?.trim();
                await confirm.click();
                await expect(dialog, `${label}: pending marks the dialog busy`).toHaveAttribute('aria-busy', 'true');
                await expect(confirm, `${label}: pending commit`).toBeDisabled();
                await expect(confirm, `${label}: pending label`).not.toHaveText(idleLabel ?? '');
                await expect(cancel, `${label}: pending blocks Cancel`).toBeDisabled();
                await expect(reason, `${label}: pending locks the rationale`).toBeDisabled();
                await page.keyboard.press('Escape');
                await expect(dialog, `${label}: Escape cannot close a pending dialog`).toBeVisible();

                // Error + retained rationale: the failure is shown in the dialog and nothing typed is lost.
                release(500);
                await expect(dialog, `${label}: no longer busy`).not.toHaveAttribute('aria-busy', 'true');
                const error = dialog.locator('[data-dialog-body="true"] [role="alert"], [data-dialog-body="true"] [role="status"]').last();
                await expect(error, `${label}: error shown in the dialog`).toBeVisible();
                expect(await renderedContrast(error), `${label}: error contrast`).toBeGreaterThanOrEqual(4.5);
                await expect(reason, `${label}: rationale retained after the error`).toHaveValue(longReason);
                await expect(confirm, `${label}: commit available to retry`).toBeEnabled();
                await expectReachable(confirm, `${label} error: commit`);

                await page.unroute(`**/api/v1/risks/${risk!.id}?*`);
                await cancel.click();
                await expect(dialog, `${label}: Cancel closes`).toBeHidden();
            }
        }
    });
});
