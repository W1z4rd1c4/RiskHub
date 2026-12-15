import type { Locator, Page, Route } from '@playwright/test';

import { expect, test } from './fixtures/auth.fixture';
import { E2E_PROCESSES, E2E_VENDORS } from './fixtures/e2e-data';
import { getApiBaseUrl, getDemoToken, getKRIByMetricName, getVendorByRegistration } from './helpers/api-auth';
import { expectPresentation, LOCALES, THEMES, withPresentation, type Locale, type Presentation } from './helpers/presentation';

/**
 * #191 (UIC-16) scoped state presentation, driven by controlled network outcomes on the real app:
 * page-level loading / unavailable / stale-with-error on the Issue, Process, KRI and Vendor detail
 * routes, section loading / error / unavailable / empty inside the KRI linked-Risk section and the
 * Dashboard KRI widgets, and genuine-empty blocks inside detail sections.
 *
 * Every state is checked for its role (status vs alert), that safe sibling content stays visible,
 * that Retry is reached with the keyboard and works, and that rendering a state never moves focus.
 * The theme/locale block repeats the core states in RiskHub/light/dark x EN/CS at 1024 and 1440.
 */

const COPY: Record<Locale, {
    retry: string;
    unavailableTitle: string;
    staleTitle: string;
    kriLoading: string;
    issueLoading: string;
    linkedRiskUnavailable: string;
    breachesFailed: string;
    currentValue: string;
    noLinkedEntities: string;
    noTransitiveVendors: string;
    noTransitiveProcesses: string;
}> = {
    en: {
        retry: 'Retry',
        unavailableTitle: 'Record unavailable',
        staleTitle: 'This information may be out of date',
        kriLoading: 'Loading KRI data…',
        issueLoading: 'Loading issue data…',
        linkedRiskUnavailable: 'Linked risk unavailable',
        breachesFailed: 'Unable to load KRI breaches',
        currentValue: 'Current Value',
        noLinkedEntities: 'No linked entities.',
        noTransitiveVendors: 'No derived vendor links.',
        noTransitiveProcesses: 'No derived process links.',
    },
    cs: {
        retry: 'Zkusit znovu',
        unavailableTitle: 'Záznam není dostupný',
        staleTitle: 'Tyto informace mohou být zastaralé',
        kriLoading: 'Načítání dat KRI…',
        issueLoading: 'Načítání dat nálezu…',
        linkedRiskUnavailable: 'Navázané riziko není k dispozici',
        breachesFailed: 'Nepodařilo se načíst porušení KRI',
        currentValue: 'Aktuální hodnota',
        noLinkedEntities: 'Žádné navázané entity.',
        noTransitiveVendors: 'Žádné odvozené vazby na dodavatele.',
        noTransitiveProcesses: 'Žádné odvozené vazby na procesy.',
    },
};

const DEFAULT: Presentation = { theme: 'riskhub', locale: 'en' };
const WIDTHS = [1024, 1440] as const;

interface Ids { issue: number; process: number; kri: number; kriRisk: number; vendor: number }

let cachedIds: Ids | null = null;

async function lookupId(collection: string, search: string, field: string, token: string): Promise<number> {
    const response = await fetch(
        `${getApiBaseUrl()}/api/v1/${collection}?search=${encodeURIComponent(search)}&limit=100`,
        { headers: { Authorization: `Bearer ${token}` } },
    );
    expect(response.ok, `${collection} fixture lookup`).toBe(true);
    const body = await response.json() as { items?: Array<Record<string, unknown>> } | Array<Record<string, unknown>>;
    const match = (Array.isArray(body) ? body : body.items ?? []).find((item) => item[field] === search);
    expect(match, `${collection} fixture "${search}"`).toBeTruthy();
    return Number(match!.id);
}

async function resolveIds(): Promise<Ids> {
    if (cachedIds) return cachedIds;
    const token = await getDemoToken({ email: 'cro@riskhub.local', fallbackUserIds: [2] });
    const [kri, vendor, issue, process] = await Promise.all([
        getKRIByMetricName('E2E-KRI-004 Fraud Detection Rate'),
        getVendorByRegistration(E2E_VENDORS.ACTIVE_PRIMARY.registration_id),
        lookupId('issues', 'E2E-ISSUE-001 Motor pricing validation backlog', 'title', token),
        lookupId('processes', E2E_PROCESSES.CLAIMS_INTAKE.l1_process, 'l1_process', token),
    ]);
    expect(kri?.id, 'KRI fixture').toBeTruthy();
    expect(vendor?.id, 'vendor fixture').toBeTruthy();
    const kriBody = await fetch(`${getApiBaseUrl()}/api/v1/kris/${kri!.id}`, { headers: { Authorization: `Bearer ${token}` } });
    const kriRisk = Number((await kriBody.json() as { risk_id: number | null }).risk_id);
    expect(kriRisk, 'KRI fixture has a linked Risk').toBeGreaterThan(0);
    cachedIds = { issue, process, kri: kri!.id, kriRisk, vendor: vendor!.id };
    return cachedIds;
}

/** Matches only the single-record GET of `/api/v1/<collection>/<id>` (not its sub-resources). */
function recordUrl(collection: string, id: number) {
    return (url: URL) => url.pathname === `/api/v1/${collection}/${id}`;
}

function isGet(route: Route): boolean {
    return route.request().method() === 'GET';
}

/**
 * One controllable outcome for the matching GETs: `hold()` parks them, `fail(status)` answers them
 * (including the parked ones) with that status, `pass()` lets them reach the backend.
 */
async function controlRequests(page: Page, url: string | ReturnType<typeof recordUrl>) {
    let mode: 'hold' | 'fail' | 'pass' = 'pass';
    let status = 500;
    let gate: Promise<void> = Promise.resolve();
    let openGate: () => void = () => undefined;
    await page.route(url, async (route) => {
        if (!isGet(route)) return route.fallback();
        if (mode === 'hold') await gate;
        if (mode === 'fail') return route.fulfill({ status, json: { detail: `controlled ${status}` } });
        return route.fallback();
    });
    return {
        hold() {
            mode = 'hold';
            gate = new Promise((resolve) => { openGate = resolve; });
        },
        fail(nextStatus: number) {
            status = nextStatus;
            mode = 'fail';
            openGate();
        },
        pass() {
            mode = 'pass';
            openGate();
        },
    };
}

/** Rewrites the JSON body of the matching GET. */
async function rewriteJson(page: Page, url: ReturnType<typeof recordUrl>, edit: (body: Record<string, unknown>) => void) {
    await page.route(url, async (route) => {
        if (!isGet(route)) return route.fallback();
        const response = await route.fetch();
        const body = await response.json() as Record<string, unknown>;
        edit(body);
        await route.fulfill({ response, json: body });
    });
}

async function open(page: Page, path: string, presentation: Presentation = DEFAULT, width = 1440) {
    await page.setViewportSize({ width, height: 900 });
    await withPresentation(page, presentation);
    await page.goto(path);
    await expectPresentation(page, presentation);
}

/** Tabs forward from the top of the document until `target` has focus (keyboard reachability). */
async function tabTo(page: Page, target: Locator, maxTabs = 250): Promise<void> {
    await page.evaluate(() => {
        (document.activeElement as HTMLElement | null)?.blur();
        window.getSelection()?.removeAllRanges();
    });
    for (let index = 0; index < maxTabs; index += 1) {
        await page.keyboard.press('Tab');
        if (await target.evaluate((element) => element === document.activeElement)) return;
    }
    throw new Error(`Tab did not reach ${target.toString()} within ${maxTabs} presses`);
}

/** The rendered type of a title: one page-title role means the same computed recipe (#185, C2-g6). */
async function titleType(title: Locator) {
    return title.evaluate((element) => {
        const style = getComputedStyle(element);
        return {
            fontFamily: style.fontFamily,
            fontSize: style.fontSize,
            fontWeight: style.fontWeight,
            letterSpacing: style.letterSpacing,
            color: style.color,
        };
    });
}

/** Rendering a state never moves focus: it is on the body or the route's own `h1` focus target. */
async function expectFocusNotMovedInto(region: Locator): Promise<void> {
    const focus = await region.evaluate((element) => {
        const active = document.activeElement;
        return {
            inside: Boolean(active && active !== document.body && element.contains(active)),
            routeTitle: Boolean(active?.hasAttribute('data-page-title')),
        };
    });
    expect(focus.inside && !focus.routeTitle, 'rendering the state moved focus into it').toBe(false);
}

async function expectNoHorizontalOverflow(page: Page): Promise<void> {
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow, 'document-level horizontal overflow').toBeLessThanOrEqual(1);
}

/** The state box lies inside its section box (it does not spill out over a sibling). */
async function expectContained(inner: Locator, outer: Locator): Promise<void> {
    const [a, b] = await Promise.all([inner.boundingBox(), outer.boundingBox()]);
    expect(a && b, 'state and section are laid out').toBeTruthy();
    expect(a!.x).toBeGreaterThanOrEqual(b!.x - 1);
    expect(a!.y).toBeGreaterThanOrEqual(b!.y - 1);
    expect(a!.x + a!.width).toBeLessThanOrEqual(b!.x + b!.width + 1);
    expect(a!.y + a!.height).toBeLessThanOrEqual(b!.y + b!.height + 1);
}

const DETAIL_FAMILIES = [
    { family: 'Issue', collection: 'issues', route: 'issues', id: (ids: Ids) => ids.issue, status: 500 },
    { family: 'Process', collection: 'processes', route: 'processes', id: (ids: Ids) => ids.process, status: 403 },
    { family: 'KRI', collection: 'kris', route: 'kris', id: (ids: Ids) => ids.kri, status: 500 },
    { family: 'Vendor', collection: 'vendors', route: 'vendors', id: (ids: Ids) => ids.vendor, status: 404 },
] as const;

test.describe('Scoped state presentation (#191)', { tag: '@ui-states' }, () => {
    for (const detail of DETAIL_FAMILIES) {
        test(`${detail.family} detail: page loading, then a ${detail.status} page state with a keyboard Retry`, async ({ croPage: page }) => {
            test.setTimeout(90_000);
            const ids = await resolveIds();
            const url = recordUrl(detail.collection, detail.id(ids));

            // Page-level loading only while the whole record is absent.
            const record = await controlRequests(page, url);
            record.hold();
            await open(page, `/${detail.route}/${detail.id(ids)}`);
            const loading = page.locator('#main-content [role="status"]').first();
            await expect(loading).toBeVisible();
            await expect(loading).not.toHaveAttribute('aria-busy');
            await expect(page.locator('#main-content [data-loading-placeholder][aria-busy="true"]')).toHaveCount(1);
            if (detail.family === 'KRI') await expect(loading).toHaveText(COPY.en.kriLoading);
            if (detail.family === 'Issue') await expect(loading).toHaveText(COPY.en.issueLoading);

            record.fail(detail.status);
            const state = page.getByTestId('detail-load-unavailable');
            await expect(state).toBeVisible({ timeout: 15_000 });
            await expect(state).toHaveAttribute('role', 'alert');
            const stateTitle = state.getByRole('heading', { level: 1, name: COPY.en.unavailableTitle });
            await expect(stateTitle).toBeVisible();
            const stateTitleType = await titleType(stateTitle);
            await expect(page.locator('#main-content [role="alert"]')).toHaveCount(1);
            await expectFocusNotMovedInto(state);
            await expectNoHorizontalOverflow(page);

            const retry = state.getByRole('button', { name: COPY.en.retry });
            await tabTo(page, retry);
            record.pass();
            await page.keyboard.press('Enter');
            await expect(state).toHaveCount(0, { timeout: 15_000 });
            await expect(page.locator('#main-content h1')).not.toHaveText(COPY.en.unavailableTitle);
            // The unavailable state's h1 and the record's h1 are one page-title role (same type).
            expect(await titleType(page.locator('#main-content h1').first()), 'page-title type').toEqual(stateTitleType);
        });
    }

    test('Issue detail: a failed refresh keeps the record under a stale banner with Retry', async ({ croPage: page }) => {
        test.setTimeout(90_000);
        const ids = await resolveIds();
        const record = await controlRequests(page, recordUrl('issues', ids.issue));
        await open(page, `/issues/${ids.issue}`);
        const title = page.locator('#main-content h1');
        await expect(title).toHaveText(/E2E-ISSUE-001/);

        // C2-S1: no fixed wait for the 30 s stale time; the route's own Refresh re-runs the record
        // query and that refetch fails, so the cached record is shown while its refresh failed.
        record.fail(500);
        const isIssue = recordUrl('issues', ids.issue);
        const refreshed = page.waitForResponse((response) => isIssue(new URL(response.url())));
        await page.getByRole('button', { name: 'Refresh', exact: true }).click();
        expect((await refreshed).status(), 'the refresh request fails').toBe(500);
        const banner = page.getByRole('alert').filter({ hasText: COPY.en.staleTitle });
        await expect(banner).toBeVisible({ timeout: 15_000 });
        // Retained data: the record stays on screen with its own title, no page replacement.
        await expect(title).toHaveText(/E2E-ISSUE-001/);
        await expect(page.getByTestId('detail-load-unavailable')).toHaveCount(0);
        await expectFocusNotMovedInto(banner);

        const retry = banner.getByRole('button', { name: COPY.en.retry });
        await tabTo(page, retry);
        record.pass();
        await page.keyboard.press('Enter');
        await expect(banner).toHaveCount(0, { timeout: 15_000 });
        await expect(title).toHaveText(/E2E-ISSUE-001/);
    });

    test('KRI linked-Risk section: loading, error with keyboard Retry, and unavailable stay inside the section', async ({ croPage: page }) => {
        test.setTimeout(90_000);
        const ids = await resolveIds();
        const risk = await controlRequests(page, recordUrl('risks', ids.kriRisk));

        risk.hold();
        await open(page, `/kris/${ids.kri}`);
        const section = page.getByTestId('kri-linked-risk-section');
        await expect(section.getByRole('status')).toBeVisible();
        await expect(page.getByRole('heading', { name: COPY.en.currentValue })).toBeVisible();

        risk.fail(500);
        const alert = section.getByRole('alert');
        await expect(alert).toBeVisible({ timeout: 15_000 });
        await expect(page.locator('#main-content [role="alert"]')).toHaveCount(1);
        await expect(page.getByRole('heading', { name: COPY.en.currentValue })).toBeVisible();
        await expect(page.getByTestId('detail-load-unavailable')).toHaveCount(0);
        await expectContained(alert, section);
        await expectFocusNotMovedInto(section);

        const retry = alert.getByRole('button', { name: COPY.en.retry });
        await tabTo(page, retry);
        risk.pass();
        await page.keyboard.press('Enter');
        await expect(section.getByRole('link')).toBeVisible({ timeout: 15_000 });
        await expect(section.getByRole('alert')).toHaveCount(0);

        // A restricted linked Risk is its own outcome: no alert, no Retry, not "empty".
        risk.fail(403);
        await page.reload();
        await expect(section.getByRole('heading', { name: COPY.en.linkedRiskUnavailable })).toBeVisible({ timeout: 15_000 });
        await expect(section.getByRole('alert')).toHaveCount(0);
        await expect(section.getByRole('button', { name: COPY.en.retry })).toHaveCount(0);
        await expect(page.getByRole('heading', { name: COPY.en.currentValue })).toBeVisible();
    });

    test('Detail genuine-empty blocks render the shared empty state inside their own section', async ({ croPage: page }) => {
        test.setTimeout(90_000);
        const ids = await resolveIds();

        await rewriteJson(page, recordUrl('issues', ids.issue), (body) => { body.links = []; body.exceptions = []; });
        await open(page, `/issues/${ids.issue}`);
        const links = page.getByRole('heading', { name: 'Linked Entities' }).locator('..');
        await expect(links.getByTestId('issue-links-empty')).toHaveText(COPY.en.noLinkedEntities);
        await expect(page.locator('#main-content [role="alert"]')).toHaveCount(0);
        // Static blocks of the loaded record are read in place: no live region announces them (C2-g5).
        const exceptions = page.getByRole('heading', { name: 'Exceptions', exact: true }).locator('..');
        await expect(exceptions.getByTestId('issue-exceptions-empty')).toBeVisible();
        await expect(links.getByRole('status')).toHaveCount(0);
        await expect(exceptions.getByRole('status')).toHaveCount(0);

        await rewriteJson(page, recordUrl('processes', ids.process), (body) => {
            (body.derived as { transitive_vendor_links: unknown[] }).transitive_vendor_links = [];
        });
        await open(page, `/processes/${ids.process}`);
        await expect(page.getByTestId('process-derived-transitive').getByTestId('process-derived-transitive-empty')).toHaveText(COPY.en.noTransitiveVendors);
        await expect(page.getByTestId('process-derived-transitive').getByRole('status')).toHaveCount(0);

        await rewriteJson(page, recordUrl('vendors', ids.vendor), (body) => {
            const derived = body.derived as { transitive_process_links: unknown[] } | null;
            if (derived) derived.transitive_process_links = [];
        });
        await open(page, `/vendors/${ids.vendor}`);
        await expect(page.getByTestId('vendor-derived-transitive').getByTestId('vendor-derived-transitive-empty')).toHaveText(COPY.en.noTransitiveProcesses);
        await expect(page.getByTestId('vendor-derived-transitive').getByRole('status')).toHaveCount(0);

        // `risk_id` 0 is the "no linked Risk" value the client treats as empty (`!riskId`).
        await rewriteJson(page, recordUrl('kris', ids.kri), (body) => { body.risk_id = 0; });
        await open(page, `/kris/${ids.kri}`);
        const linked = page.getByTestId('kri-linked-risk-section');
        await expect(linked.getByTestId('kri-linked-risk-empty')).toHaveAttribute('role', 'status');
        await expect(linked.getByRole('alert')).toHaveCount(0);
    });

    test('Dashboard KRI widgets: loading, empty and a failure with keyboard Retry stay inside their card', async ({ croPage: page }) => {
        test.setTimeout(90_000);
        const requestCounts = { breaches: 0, overdue: 0, dueSoon: 0 };
        page.on('request', (request) => {
            if (request.method() !== 'GET') return;
            const path = new URL(request.url()).pathname;
            if (path.endsWith('/api/v1/kris/breaches')) requestCounts.breaches += 1;
            if (path.endsWith('/api/v1/kris/overdue')) requestCounts.overdue += 1;
            if (path.endsWith('/api/v1/kris/due-soon')) requestCounts.dueSoon += 1;
        });
        const breaches = await controlRequests(page, '**/api/v1/kris/breaches*');
        breaches.hold();
        await page.route('**/api/v1/kris/overdue*', (route) => (isGet(route) ? route.fulfill({ json: [] }) : route.fallback()));
        await page.route('**/api/v1/kris/due-soon*', (route) => (isGet(route) ? route.fulfill({ json: [] }) : route.fallback()));
        await open(page, '/');
        const breachWidget = page.getByTestId('dashboard-kri-breach-widget');
        const statusWidget = page.getByTestId('dashboard-kri-status-widget');
        await expect(breachWidget.getByRole('status')).toBeVisible({ timeout: 20_000 });
        // Genuine empty (both lists empty) is a status, not an error and not zero.
        await expect(statusWidget.getByTestId('widget-empty')).toHaveAttribute('role', 'status');

        breaches.fail(500);
        const alert = breachWidget.getByRole('alert');
        await expect(alert).toBeVisible({ timeout: 15_000 });
        await expect(alert).toContainText(COPY.en.breachesFailed);
        await expect(page.locator('#main-content [role="alert"]')).toHaveCount(1);
        await expect(statusWidget).toBeVisible();
        await expect(page.getByTestId('dashboard-control-trend-card')).toBeVisible();
        await expect(page.getByTestId('dashboard-gross-risk-matrix-card')).toBeVisible();
        await expectContained(alert, breachWidget);
        await expectFocusNotMovedInto(breachWidget);

        // Retry scope (C2-P3): count the GETs per widget route; Retry re-runs only the breach request.
        const before = { ...requestCounts };
        const retry = alert.getByRole('button', { name: COPY.en.retry });
        await tabTo(page, retry);
        breaches.pass();
        const retried = page.waitForResponse((response) => /\/api\/v1\/kris\/breaches/.test(response.url())
            && response.request().method() === 'GET' && response.ok());
        await page.keyboard.press('Enter');
        const retriedBreaches = await (await retried).json() as unknown[];
        await expect(breachWidget.getByRole('alert')).toHaveCount(0, { timeout: 15_000 });
        expect(retriedBreaches.length, 'seeded active breaches').toBeGreaterThan(0);
        await expect(breachWidget.getByTestId('kri-breach-total')).toHaveText(String(retriedBreaches.length));
        expect(requestCounts.breaches - before.breaches, 'breach GETs caused by Retry').toBe(1);
        expect(requestCounts.overdue - before.overdue, 'overdue GETs caused by the breach Retry').toBe(0);
        expect(requestCounts.dueSoon - before.dueSoon, 'due-soon GETs caused by the breach Retry').toBe(0);
    });

    test.describe('in every theme and locale at 1024 and 1440', () => {
        for (const theme of THEMES) {
            for (const locale of LOCALES) {
                test(`page, section and widget failures: ${theme} ${locale}`, async ({ croPage: page }) => {
                    test.setTimeout(120_000);
                    const ids = await resolveIds();
                    const copy = COPY[locale];
                    const presentation = { theme, locale };
                    (await controlRequests(page, recordUrl('issues', ids.issue))).fail(403);
                    (await controlRequests(page, recordUrl('risks', ids.kriRisk))).fail(500);
                    (await controlRequests(page, '**/api/v1/kris/breaches*')).fail(500);

                    for (const width of WIDTHS) {
                        await open(page, `/issues/${ids.issue}`, presentation, width);
                        const pageState = page.getByTestId('detail-load-unavailable');
                        await expect(pageState).toHaveAttribute('role', 'alert', { timeout: 15_000 });
                        await expect(pageState.getByRole('heading', { level: 1, name: copy.unavailableTitle })).toBeVisible();
                        await expect(pageState.getByRole('button', { name: copy.retry })).toBeVisible();
                        await expectNoHorizontalOverflow(page);

                        await open(page, `/kris/${ids.kri}`, presentation, width);
                        const section = page.getByTestId('kri-linked-risk-section');
                        const sectionAlert = section.getByRole('alert');
                        await expect(sectionAlert).toBeVisible({ timeout: 15_000 });
                        await expect(sectionAlert.getByRole('button', { name: copy.retry })).toBeVisible();
                        await expect(page.getByRole('heading', { name: copy.currentValue })).toBeVisible();
                        await expectContained(sectionAlert, section);
                        await expectFocusNotMovedInto(section);
                        await expectNoHorizontalOverflow(page);

                        await open(page, '/', presentation, width);
                        const widget = page.getByTestId('dashboard-kri-breach-widget');
                        const widgetAlert = widget.getByRole('alert');
                        await expect(widgetAlert).toContainText(copy.breachesFailed, { timeout: 20_000 });
                        await expect(widgetAlert.getByRole('button', { name: copy.retry })).toBeVisible();
                        await expect(page.getByTestId('dashboard-kri-status-widget')).toBeVisible();
                        await expectContained(widgetAlert, widget);
                        await expectNoHorizontalOverflow(page);
                    }
                });
            }
        }
    });
});
