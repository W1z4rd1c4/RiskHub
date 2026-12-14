import { expect, test, type Locator, type Page, type Request, type Route, type TestInfo } from '@playwright/test';

import { getApiBaseUrl, getDemoTokenByAccountName } from './helpers/api-auth';
import { DEMO_ACCOUNTS, loginAsDemoUser, logout } from './helpers/login';
import { measureRenderedContrast, type Rgba } from './helpers/renderedContrast';
import { waitForDataLoad } from './helpers/wait';

/**
 * #184 criteria 1, 5 and 8: a bounded per-consumer inventory of the colour pairs that the named
 * consumers actually render in RiskHub, light and dark. For a handful of text-bearing elements per
 * consumer and meaningful state (populated, selected, entered value, hover, keyboard focus, pending,
 * error, disabled) it records the computed
 * foreground and the composited background (element plus every translucent ancestor, so tinted,
 * hover-free and glass surfaces are measured as painted) and asserts the applicable contrast target:
 * 4.5:1 for text, 3:1 for large text. Disabled controls are recorded without a target (WCAG 1.4.3
 * exempts inactive components). The full inventory is attached to the report per theme.
 */
type Theme = 'riskhub' | 'light' | 'dark';
type State = 'populated' | 'selected' | 'entered' | 'hover' | 'focus' | 'pending' | 'error' | 'disabled';

const THEMES: readonly Theme[] = ['riskhub', 'light', 'dark'];

interface InventoryRow {
    consumer: string;
    state: State;
    label: string;
    foreground: string;
    background: string;
    ratio: number;
    required: number | null;
    gradient: boolean;
}

const rgba = ([r, g, b, a]: Rgba) => `rgba(${Math.round(r)}, ${Math.round(g)}, ${Math.round(b)}, ${Math.round(a * 100) / 100})`;

async function seedTheme(page: Page, theme: Theme): Promise<void> {
    await page.addInitScript((value) => {
        localStorage.setItem('riskhub-theme', value);
        localStorage.setItem('riskhub-language', 'en');
    }, theme);
    await page.route('**/api/v1/preferences', async (route, request) => {
        if (request.method() !== 'GET') return route.continue();
        return route.fulfill({ json: { theme, language: 'en' } });
    });
}

async function visit(page: Page, path: string, theme: Theme): Promise<void> {
    await page.goto(path);
    await page.waitForLoadState('networkidle');
    await waitForDataLoad(page, 30_000);
    await expect(page.getByRole('main')).toBeVisible();
    await expect(page.locator('html')).toHaveClass(new RegExp(`theme-${theme}`));
    // Entrance motion settles before colours are sampled.
    await page.getByRole('main').evaluate(async (main) => {
        await Promise.all(main.getAnimations({ subtree: true })
            .filter((animation) => animation.effect?.getComputedTiming().iterations !== Infinity)
            .map((animation) => animation.finished.catch(() => undefined)));
    });
}

async function firstRecordPath(page: Page, apiPath: string, routePrefix: string): Promise<string> {
    const token = await getDemoTokenByAccountName(DEMO_ACCOUNTS.CRO);
    const response = await page.request.get(new URL(apiPath, getApiBaseUrl()).toString(), {
        headers: { Authorization: `Bearer ${token}` },
    });
    expect(response.ok(), `fixture lookup ${apiPath}`).toBe(true);
    const body = await response.json() as { items?: Array<{ id: number }> } | Array<{ id: number }>;
    const record = Array.isArray(body) ? body[0] : body.items?.[0];
    expect(record?.id, `runtime fixture ${routePrefix}`).toBeTruthy();
    return `${routePrefix}/${record!.id}`;
}

/**
 * Measures the first text-bearing element at or inside `locator` (its own text node), so a
 * container probe measures the text the user reads rather than the container's inherited colour.
 */
async function record(
    rows: InventoryRow[],
    consumer: string,
    state: State,
    label: string,
    locator: Locator,
): Promise<void> {
    await expect(locator, `${consumer} ${state} ${label}`).toBeVisible();
    const marked = await locator.evaluate((element) => {
        const hasOwnText = (node: Element) => Array.from(node.childNodes)
            .some((child) => child.nodeType === Node.TEXT_NODE && (child.textContent ?? '').trim().length > 0);
        // A text field paints its entered value with its own colour on its own background.
        const target = hasOwnText(element) || element.matches('input, textarea')
            ? element
            : Array.from(element.querySelectorAll('*')).find((node) => hasOwnText(node) && node.closest('svg, .sr-only') === null);
        if (!target) return false;
        document.querySelectorAll('[data-contrast-probe]').forEach((node) => node.removeAttribute('data-contrast-probe'));
        target.setAttribute('data-contrast-probe', '');
        return true;
    });
    expect(marked, `${consumer} ${state} ${label}: has visible text`).toBe(true);
    const probe = locator.page().locator('[data-contrast-probe]');
    const sample = await probe.evaluate(measureRenderedContrast);
    const large = await probe.evaluate((element) => {
        const style = getComputedStyle(element);
        const size = Number.parseFloat(style.fontSize);
        return size >= 24 || (size >= 18.66 && Number.parseInt(style.fontWeight, 10) >= 700);
    });
    await probe.evaluate((element) => element.removeAttribute('data-contrast-probe'));
    rows.push({
        consumer,
        state,
        label,
        foreground: rgba(sample.foreground),
        background: rgba(sample.background),
        ratio: Math.round(sample.ratio * 100) / 100,
        required: state === 'disabled' ? null : large ? 3 : 4.5,
        gradient: sample.gradient,
    });
}

/** Waits for the element's running transitions (hover/focus colours) to finish. */
async function settled(locator: Locator): Promise<void> {
    await locator.evaluate((element) => Promise.all(
        element.getAnimations().map((animation) => animation.finished.catch(() => undefined)),
    ));
}

/** Hover and keyboard-focus pairs of one interactive element (pointer parked between them). */
async function recordInteraction(rows: InventoryRow[], consumer: string, label: string, locator: Locator): Promise<void> {
    const page = locator.page();
    await locator.hover();
    await settled(locator);
    await record(rows, consumer, 'hover', label, locator);
    await page.mouse.move(0, 0);
    await page.keyboard.press('Shift');
    await locator.focus();
    await expect(locator, `${consumer} ${label} keyboard focus`).toBeFocused();
    await settled(locator);
    await record(rows, consumer, 'focus', label, locator);
    await locator.blur();
}

/** A register search field with a typed value. */
async function recordEnteredSearch(page: Page, theme: Theme, rows: InventoryRow[], consumer: string, path: string, prefix: string): Promise<void> {
    await visit(page, path, theme);
    const search = page.getByTestId(`${prefix}-search-input`);
    await search.fill('E2E');
    await expect(search).toHaveValue('E2E');
    await record(rows, consumer, 'entered', 'register search value', search);
}

async function inventoryControl(page: Page, theme: Theme, rows: InventoryRow[]): Promise<void> {
    const path = await firstRecordPath(page, '/api/v1/controls?skip=0&limit=1', '/controls');
    // Error: the linked-risks request fails while the control itself loads.
    const linkedRisks = new RegExp(`/api/v1${path}/risks(?:\\?.*)?$`);
    await page.route(linkedRisks, (route, request) => (
        request.method() === 'GET' ? route.fulfill({ status: 500, json: { detail: 'Injected failure' } }) : route.continue()
    ));
    await visit(page, path, theme);
    const stack = page.getByTestId('control-overview-sections');
    await record(rows, 'Control', 'populated', 'title (h1)', page.getByRole('heading', { level: 1 }));
    await record(rows, 'Control', 'populated', 'overview card title', stack.getByRole('heading', { level: 2 }).first());
    await record(rows, 'Control', 'populated', 'overview field label', stack.locator('.text-eyebrow').first());
    await record(rows, 'Control', 'populated', 'linked-risk count badge', page.getByTestId('control-linked-risk-count'));
    await record(rows, 'Control', 'selected', 'active detail tab', page.getByRole('tab', { selected: true }).first());
    await record(rows, 'Control', 'error', 'linked-risks error', stack.getByRole('alert').first());
    await recordInteraction(rows, 'Control', 'inactive detail tab', page.getByRole('tab', { selected: false }).first());
    await page.unroute(linkedRisks);
    await recordEnteredSearch(page, theme, rows, 'Control', '/controls', 'controls');
}

async function inventoryProcess(page: Page, theme: Theme, rows: InventoryRow[]): Promise<void> {
    const path = await firstRecordPath(page, '/api/v1/processes?skip=0&limit=1', '/processes');
    await visit(page, path, theme);
    const main = page.getByRole('main');
    await record(rows, 'Process', 'populated', 'title (h1)', page.getByRole('heading', { level: 1 }));
    await record(rows, 'Process', 'populated', 'detail field label', main.locator('dt').first());
    await record(rows, 'Process', 'populated', 'detail field value', main.locator('dd').first());
    await record(rows, 'Process', 'populated', 'derived vendor count', page.getByTestId('process-derived-vendor-count'));
    const selectedTab = page.getByRole('tab', { selected: true });
    if (await selectedTab.count()) await record(rows, 'Process', 'selected', 'active detail tab', selectedTab.first());
    await recordInteraction(rows, 'Process', 'Edit process action', page.getByRole('button', { name: 'Edit process', exact: true }));
    await recordEnteredSearch(page, theme, rows, 'Process', '/processes', 'processes');
}

async function inventoryIssue(page: Page, theme: Theme, rows: InventoryRow[]): Promise<void> {
    const path = await firstRecordPath(page, '/api/v1/issues?skip=0&limit=1', '/issues');
    await visit(page, path, theme);
    const panel = page.getByTestId('issue-overview-panel');
    await record(rows, 'Issue', 'populated', 'title (h1)', page.getByRole('heading', { level: 1 }));
    await record(rows, 'Issue', 'populated', 'overview field label', panel.locator('dt').first());
    await record(rows, 'Issue', 'populated', 'overview field value', panel.locator('dd').first());
    await record(rows, 'Issue', 'selected', 'active detail tab', page.getByRole('tab', { selected: true }).first());
    await recordInteraction(rows, 'Issue', 'inactive detail tab', page.getByRole('tab', { selected: false }).first());
    await recordEnteredSearch(page, theme, rows, 'Issue', '/issues', 'issues');
}

async function inventoryDashboard(page: Page, theme: Theme, rows: InventoryRow[]): Promise<void> {
    // Error: the KRI breach widget's own request fails; the rest of the overview renders.
    await page.route('**/api/v1/kris/breaches*', (route) => route.fulfill({ status: 500, json: { detail: 'Injected failure' } }));
    await visit(page, '/', theme);
    const kpi = page.getByTestId('dashboard-stat-grid').locator(':scope > *').first();
    await record(rows, 'Dashboard', 'populated', 'KPI title', kpi.locator('p').first());
    await record(rows, 'Dashboard', 'populated', 'KPI value', kpi.locator('p').nth(1));
    await record(rows, 'Dashboard', 'populated', 'issues summary row label', page.getByTestId('issues-summary-open'));
    const departments = page.getByRole('region', { name: /Departmental/i }).getByRole('row').nth(1);
    await record(rows, 'Dashboard', 'populated', 'department table cell', departments.getByRole('cell').first());
    const legend = page.locator('[data-chart-legend] button').first();
    await record(rows, 'Dashboard', 'populated', 'category legend toggle', legend);
    await legend.click();
    await expect(legend).toHaveAttribute('aria-pressed', 'true');
    await page.mouse.move(0, 0);
    await record(rows, 'Dashboard', 'selected', 'pressed category legend toggle', legend);
    await legend.click();
    await record(rows, 'Dashboard', 'error', 'KRI breach widget error', page.getByTestId('dashboard-kri-breach-widget').getByRole('alert').first());
    await page.unroute('**/api/v1/kris/breaches*');
    await recordInteraction(rows, 'Dashboard', 'category legend toggle', legend);

    // Pending: the summary export request is held, then failed (nothing is downloaded).
    const exportRoute = '**/api/v1/reports/summary/export*';
    let release: () => void = () => undefined;
    const held = new Promise<void>((resolve) => { release = resolve; });
    await page.route(exportRoute, async (route) => {
        await held;
        await route.fulfill({ status: 500, json: { detail: 'Injected failure' } });
    });
    await page.getByRole('button', { name: 'Export overview summary (CSV)' })
        .evaluate((element) => element.setAttribute('data-inventory-export', ''));
    const exportButton = page.locator('[data-inventory-export]');
    await exportButton.click();
    await expect(exportButton).toHaveAttribute('aria-busy', 'true');
    await page.mouse.move(0, 0);
    await record(rows, 'Dashboard', 'pending', 'exporting summary action', exportButton);
    release();
    await expect(exportButton).not.toHaveAttribute('aria-busy', 'true');
    await page.unroute(exportRoute);
}

async function inventoryAdmin(page: Page, theme: Theme, rows: InventoryRow[]): Promise<void> {
    await visit(page, '/admin', theme);
    await record(rows, 'Admin', 'populated', 'page title (h1)', page.getByRole('heading', { level: 1 }));
    await record(rows, 'Admin', 'selected', 'active console tab', page.getByRole('tab', { selected: true }).first());
    await page.getByRole('tab', { name: 'Audit Logs' }).click();
    const auditTable = page.getByRole('tabpanel').getByRole('table').first();
    await expect(auditTable).toBeVisible();
    await record(rows, 'Admin', 'populated', 'audit table header', auditTable.getByRole('columnheader').first());
    await record(rows, 'Admin', 'populated', 'audit table cell', auditTable.getByRole('row').nth(1).getByRole('cell').first());
    await recordInteraction(rows, 'Admin', 'inactive console tab', page.getByRole('tab', { selected: false }).first());
    // Disabled: an invalid (cleared) log setting disables Save settings; nothing is submitted.
    const panel = page.getByRole('tabpanel');
    const setting = panel.getByRole('spinbutton').first();
    const original = await setting.inputValue();
    await setting.fill('');
    const save = panel.getByRole('button', { name: 'Save settings' });
    await expect(save).toBeDisabled();
    await record(rows, 'Admin', 'disabled', 'disabled Save settings', save);
    // Entered: a valid typed value in the same setting.
    await setting.fill(String(Number(original || '30') + 1));
    await record(rows, 'Admin', 'entered', 'log setting value', setting);
    // Pending: the save request is held, then failed, so the setting is never changed.
    let release: () => void = () => undefined;
    const held = new Promise<void>((resolve) => { release = resolve; });
    const saveRoute = async (route: Route, request: Request) => {
        if (request.method() === 'GET') return route.fallback();
        await held;
        return route.fulfill({ status: 500, json: { detail: 'Injected failure' } });
    };
    await page.route('**/api/v1/admin/**', saveRoute);
    await expect(save).toBeEnabled();
    // The busy label replaces "Save settings", so keep a handle that does not depend on the name.
    await save.evaluate((element) => element.setAttribute('data-inventory-save', ''));
    const saving = panel.locator('[data-inventory-save]');
    await saving.click();
    await expect(saving).toHaveAttribute('aria-busy', 'true');
    await page.mouse.move(0, 0);
    await record(rows, 'Admin', 'pending', 'saving settings action', saving);
    release();
    await expect(saving).not.toHaveAttribute('aria-busy', 'true');
    await page.unroute('**/api/v1/admin/**', saveRoute);
}

function expectTargets(rows: InventoryRow[], theme: Theme): void {
    const failures = rows
        .filter((row) => row.required !== null && (row.gradient || row.ratio < row.required))
        .map((row) => `${row.consumer} ${row.state} ${row.label}: ${row.gradient ? 'unmeasurable (gradient)' : `${row.ratio}:1 < ${row.required}:1`} `
            + `(${row.foreground} on ${row.background})`);
    expect(failures, `${theme}: consumer pairs below their contrast target`).toEqual([]);
}

for (const theme of THEMES) {
    test(`records and meets consumer contrast pairs in ${theme}`, async ({ page }, testInfo: TestInfo) => {
        test.setTimeout(240_000);
        await page.setViewportSize({ width: 1440, height: 900 });
        await seedTheme(page, theme);
        const rows: InventoryRow[] = [];

        await loginAsDemoUser(page, DEMO_ACCOUNTS.CRO);
        await inventoryControl(page, theme, rows);
        await inventoryProcess(page, theme, rows);
        await inventoryIssue(page, theme, rows);
        await inventoryDashboard(page, theme, rows);
        await logout(page);
        await loginAsDemoUser(page, DEMO_ACCOUNTS.ADMIN);
        await inventoryAdmin(page, theme, rows);

        await testInfo.attach(`consumer-contrast-inventory-${theme}`, {
            body: JSON.stringify(rows, null, 2),
            contentType: 'application/json',
        });
        // Every consumer and every state that the inventory claims is actually present.
        for (const consumer of ['Control', 'Process', 'Issue', 'Dashboard', 'Admin']) {
            expect(rows.some((row) => row.consumer === consumer && row.state === 'populated'), `${consumer} populated`).toBe(true);
        }
        for (const state of ['selected', 'error', 'disabled', 'pending'] as const) {
            expect(rows.some((row) => row.state === state), `${theme}: ${state} pairs recorded`).toBe(true);
        }
        for (const consumer of ['Control', 'Process', 'Issue', 'Dashboard', 'Admin']) {
            for (const state of ['hover', 'focus'] as const) {
                expect(rows.some((row) => row.consumer === consumer && row.state === state), `${consumer} ${state}`).toBe(true);
            }
        }
        for (const consumer of ['Control', 'Process', 'Issue', 'Admin']) {
            expect(rows.some((row) => row.consumer === consumer && row.state === 'entered'), `${consumer} entered value`).toBe(true);
        }
        expectTargets(rows, theme);
    });
}
