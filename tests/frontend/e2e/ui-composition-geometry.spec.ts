import type { Locator, Page, Route } from '@playwright/test';

import { expect, test } from './fixtures/auth.fixture';
import { E2E_RISKS } from './fixtures/e2e-data';
import {
    getApiBaseUrl,
    getControlByName,
    getDemoToken,
    getKRIByMetricName,
    getRiskByCode,
} from './helpers/api-auth';
import { waitForDataLoad } from './helpers/wait';

/**
 * #183 (UIC-01/02/03) and #191 (UIC-17) rendered geometry on the real app shell.
 *
 * Theme × locale is one test each (the repository's parameterised-E2E pattern, cf.
 * kri-restore-outcomes.spec.ts); every test resizes the already-loaded page through the four
 * supported desktop viewports instead of reloading per viewport, so the full
 * 4 viewports × 3 themes × 2 locales matrix stays a few minutes long.
 */
const VIEWPORTS = [
    { width: 1024, height: 600 },
    { width: 1280, height: 720 },
    { width: 1440, height: 900 },
    { width: 1920, height: 1080 },
] as const;
const THEMES = ['riskhub', 'dark', 'light'] as const;
const LOCALES = ['en', 'cs'] as const;

/** PageContainer rhythm (`space-y-8`): the one named section gap of an overview stack. */
const SECTION_GAP_PX = 32;
/** Tailwind `xl`: from here the KRI widgets form the chart's side column. */
const DASHBOARD_SIDE_COLUMN_MIN_WIDTH = 1280;
/** STAT_GRID track minimum (11rem). */
const MIN_KPI_TRACK_PX = 176;

type Theme = (typeof THEMES)[number];
type Locale = (typeof LOCALES)[number];
type Box = { top: number; bottom: number; left: number; right: number; width: number; height: number };

const DETAIL_FIXTURES = {
    control: 'E2E-CTRL-001 Motor UW Pricing Validation',
    issue: 'E2E-ISSUE-001 Motor pricing validation backlog',
    kri: 'E2E-KRI-004 Fraud Detection Rate',
} as const;

async function usePresentation(page: Page, theme: Theme, locale: Locale): Promise<void> {
    await page.route('**/api/v1/preferences', async (route, request) => {
        if (request.method() !== 'GET') {
            await route.continue();
            return;
        }
        await route.fulfill({ json: { theme, language: locale } });
    });
    await page.addInitScript(({ theme: storedTheme, locale: storedLocale }) => {
        localStorage.setItem('riskhub-theme', storedTheme);
        localStorage.setItem('riskhub-language', storedLocale);
    }, { theme, locale });
}

async function visit(page: Page, path: string, theme: Theme, locale: Locale): Promise<void> {
    await page.goto(path);
    await page.waitForLoadState('networkidle');
    await waitForDataLoad(page, 30_000);
    await expect(page.getByRole('main')).toBeVisible();
    await expect(page.locator('html')).toHaveClass(new RegExp(`theme-${theme}`));
    await expect(page.locator('html')).toHaveAttribute('lang', new RegExp(`^${locale}`));
}

/** Resolves once the boxes stop moving (entrance motion, reflow and late sidecar loads have settled). */
async function settledBoxes(locator: Locator): Promise<Box[]> {
    const read = async () => JSON.stringify(await locator.evaluateAll((elements) => elements.map((element) => {
        const rect = element.getBoundingClientRect();
        return {
            top: rect.top, bottom: rect.bottom, left: rect.left, right: rect.right,
            width: rect.width, height: rect.height,
        };
    })));
    let previous = await read();
    let stableReads = 0;
    await expect.poll(async () => {
        const next = await read();
        stableReads = next === previous ? stableReads + 1 : 0;
        previous = next;
        return stableReads >= 3;
    }, { intervals: [200], timeout: 15_000 }).toBe(true);
    return JSON.parse(previous) as Box[];
}

async function expectNoHorizontalScroll(page: Page, label: string): Promise<void> {
    const geometry = await page.evaluate(() => {
        const main = document.querySelector('main');
        return {
            documentClient: document.documentElement.clientWidth,
            documentScroll: document.documentElement.scrollWidth,
            bodyScroll: document.body.scrollWidth,
            mainClient: main?.clientWidth ?? 0,
            mainScroll: main?.scrollWidth ?? 0,
        };
    });
    expect(geometry.documentScroll, `${label}: document scrolls horizontally`).toBeLessThanOrEqual(geometry.documentClient + 1);
    expect(geometry.bodyScroll, `${label}: body scrolls horizontally`).toBeLessThanOrEqual(geometry.documentClient + 1);
    expect(geometry.mainScroll, `${label}: main scrolls horizontally`).toBeLessThanOrEqual(geometry.mainClient + 1);
}

function expectContainedBox(child: Box, parent: Box, label: string): void {
    expect(child.left, `${label} left edge`).toBeGreaterThanOrEqual(parent.left - 1);
    expect(child.right, `${label} right edge`).toBeLessThanOrEqual(parent.right + 1);
    expect(child.top, `${label} top edge`).toBeGreaterThanOrEqual(parent.top - 1);
    expect(child.bottom, `${label} bottom edge`).toBeLessThanOrEqual(parent.bottom + 1);
}

function overlaps(a: Box, b: Box): boolean {
    return a.left < b.right - 1 && a.right > b.left + 1 && a.top < b.bottom - 1 && a.bottom > b.top + 1;
}

async function resolveDetailPaths(): Promise<Record<'risk' | 'control' | 'kri' | 'issue', string>> {
    const [risk, control, kri] = await Promise.all([
        getRiskByCode(E2E_RISKS.PRIORITY_PRIVILEGED_APPROVAL.code),
        getControlByName(DETAIL_FIXTURES.control),
        getKRIByMetricName(DETAIL_FIXTURES.kri),
    ]);
    const token = await getDemoToken({ email: 'risk.manager@riskhub.local', fallbackUserIds: [3] });
    const response = await fetch(`${getApiBaseUrl()}/api/v1/issues?search=${encodeURIComponent('E2E-ISSUE-001')}`, {
        headers: { Authorization: `Bearer ${token}` },
    });
    expect(response.ok, 'issue fixture lookup').toBe(true);
    const issues = await response.json() as { items: Array<{ id: number; title: string }> };
    const issue = issues.items.find((item) => item.title === DETAIL_FIXTURES.issue);
    expect(risk?.id, 'risk fixture').toBeTruthy();
    expect(control?.id, 'control fixture').toBeTruthy();
    expect(kri?.id, 'KRI fixture').toBeTruthy();
    expect(issue?.id, 'issue fixture').toBeTruthy();
    return {
        risk: `/risks/${risk!.id}`,
        control: `/controls/${control!.id}`,
        kri: `/kris/${kri!.id}`,
        issue: `/issues/${issue!.id}`,
    };
}

/** UIC-01: every consecutive visible section of an overview owns the same 32px gap. */
const OVERVIEW_STACK_TEST_IDS = {
    risk: 'risk-overview-sections',
    control: 'control-overview-sections',
    kri: 'kri-overview-sections',
    issue: 'issue-overview-panel',
} as const;

async function expectOverviewSectionRhythm(page: Page, family: keyof typeof OVERVIEW_STACK_TEST_IDS, label: string): Promise<void> {
    const stack = page.getByTestId(OVERVIEW_STACK_TEST_IDS[family]);
    await expect(stack, `${label}: ${family} overview owns a section stack`).toBeVisible();
    const sections = stack.locator(':scope > *');
    await expect.poll(() => sections.count()).toBeGreaterThanOrEqual(2);
    const boxes = (await settledBoxes(sections)).filter((box) => box.height > 0);
    expect(boxes.length, `${label}: visible ${family} sections`).toBeGreaterThanOrEqual(2);
    const gaps = boxes.slice(1).map((box, index) => Math.round(box.top - boxes[index].bottom));
    expect(gaps, `${label}: ${family} overview section gaps`).toEqual(gaps.map(() => SECTION_GAP_PX));
}

/** UIC-17: the linked-Risk action copy is readable without hover and on keyboard focus. */
async function expectKriLinkedRiskActionVisible(page: Page, label: string): Promise<void> {
    const action = page.getByTestId('kri-linked-risk-action');
    await expect(action).toBeVisible();
    await page.mouse.move(0, 0);
    const resting = await action.evaluate((element) => {
        const style = getComputedStyle(element);
        return { opacity: Number(style.opacity), fontSize: Number.parseFloat(style.fontSize), transform: style.transform };
    });
    expect(resting.opacity, `${label}: action label opacity without hover`).toBe(1);
    expect(resting.fontSize, `${label}: action label size`).toBeGreaterThanOrEqual(12);
    const link = page.getByRole('link').filter({ has: action });
    await link.focus();
    await expect(link).toBeFocused();
    expect(Number(await action.evaluate((element) => getComputedStyle(element).opacity)), `${label}: action on focus`).toBe(1);
    await link.blur();
}

/** UIC-03: chart + KRI side column at xl and wider; a deliberate two-up row below the chart otherwise. */
async function expectDashboardKriWidgetPlacement(page: Page, viewportWidth: number, label: string): Promise<void> {
    const [chart] = await settledBoxes(page.getByTestId('dashboard-control-trend-card'));
    const [breach] = await settledBoxes(page.getByTestId('dashboard-kri-breach-widget'));
    const [status] = await settledBoxes(page.getByTestId('dashboard-kri-status-widget'));
    if (viewportWidth >= DASHBOARD_SIDE_COLUMN_MIN_WIDTH) {
        for (const [name, widget] of [['breach', breach], ['status', status]] as const) {
            expect(widget.left, `${label}: ${name} widget right of the chart`).toBeGreaterThanOrEqual(chart.right - 1);
            expect(widget.top, `${label}: ${name} widget within the chart's rows (top)`).toBeGreaterThanOrEqual(chart.top - 1);
            expect(widget.bottom, `${label}: ${name} widget within the chart's rows (bottom)`).toBeLessThanOrEqual(chart.bottom + 1);
        }
        expect(status.top, `${label}: status widget below the breach widget`).toBeGreaterThanOrEqual(breach.bottom - 1);
        expect(Math.abs(status.left - breach.left), `${label}: one side column`).toBeLessThanOrEqual(1);
    } else {
        for (const [name, widget] of [['breach', breach], ['status', status]] as const) {
            expect(widget.top, `${label}: ${name} widget stacks below the chart`).toBeGreaterThanOrEqual(chart.bottom - 1);
            expect(widget.left, `${label}: ${name} widget left edge`).toBeGreaterThanOrEqual(chart.left - 1);
            expect(widget.right, `${label}: ${name} widget right edge`).toBeLessThanOrEqual(chart.right + 1);
        }
        expect(Math.abs(status.top - breach.top), `${label}: the two widgets share one deliberate row`).toBeLessThanOrEqual(1);
        expect(status.left, `${label}: status widget beside the breach widget`).toBeGreaterThanOrEqual(breach.right - 1);
    }
    for (const kind of ['gross', 'net'] as const) {
        const matrix = page.getByTestId(`dashboard-${kind}-risk-matrix-card`);
        await expect(matrix, `${label}: ${kind} matrix card`).toHaveCount(1);
        const [card] = await settledBoxes(matrix);
        const contents = await settledBoxes(matrix.locator('[title]'));
        expect(contents.length, `${label}: ${kind} matrix cells`).toBe(25);
        for (const cell of contents) expectContainedBox(cell, card, `${label}: ${kind} risk matrix cell`);
    }
}

/** UIC-02: KPI cards never overlap, clip or shrink below the track minimum for 3–6 visible metrics. */
async function expectKpiGrid(page: Page, expectedCards: number, label: string): Promise<void> {
    const grid = page.getByTestId('dashboard-stat-grid');
    const cards = grid.locator(':scope > *');
    await expect(cards).toHaveCount(expectedCards);
    const [gridBox] = await settledBoxes(grid);
    const boxes = await settledBoxes(cards);
    boxes.forEach((box, index) => {
        expectContainedBox(box, gridBox, `${label}: KPI card ${index + 1}`);
        expect(box.width, `${label}: KPI card ${index + 1} track`).toBeGreaterThanOrEqual(MIN_KPI_TRACK_PX - 1);
        boxes.slice(index + 1).forEach((other, offset) => {
            expect(overlaps(box, other), `${label}: KPI cards ${index + 1}/${index + offset + 2} overlap`).toBe(false);
        });
    });
    const clipped = await cards.evaluateAll((elements) => elements
        .filter((element) => element.scrollWidth > element.clientWidth + 1 || element.scrollHeight > element.clientHeight + 1)
        .map((element) => element.textContent ?? ''));
    expect(clipped, `${label}: KPI card content clipped`).toEqual([]);
}

/** #181 residual: the operational freshness timestamp reads at 12px+ in sentence case, not as an eyebrow. */
async function expectReadableFreshness(page: Page, label: string): Promise<void> {
    const freshness = page.getByTestId('dashboard-freshness');
    await expect(freshness.locator('time')).toBeVisible();
    for (const part of [freshness, freshness.locator('time')]) {
        const style = await part.evaluate((element) => {
            const computed = getComputedStyle(element);
            return { fontSize: Number.parseFloat(computed.fontSize), textTransform: computed.textTransform };
        });
        expect(style.fontSize, `${label}: freshness font size`).toBeGreaterThanOrEqual(12);
        expect(style.textTransform, `${label}: freshness case`).toBe('none');
    }
}

/** Independent capability fixtures for 6/5/4/3 visible KPI cards; no metric is fabricated. */
const KPI_FIXTURES = [
    { cards: 6, readControls: true, vendorMetrics: true, issueMetrics: true },
    { cards: 5, readControls: true, vendorMetrics: false, issueMetrics: true },
    { cards: 4, readControls: true, vendorMetrics: false, issueMetrics: false },
    { cards: 3, readControls: false, vendorMetrics: false, issueMetrics: false },
] as const;

async function useKpiFixture(page: Page, fixture: (typeof KPI_FIXTURES)[number]): Promise<void> {
    await page.unroute('**/api/v1/dashboard/overview*');
    await page.unroute('**/api/v1/auth/me');
    await page.unroute('**/api/v1/auth/refresh');
    await page.unroute('**/api/v1/auth/me/capabilities');
    await page.unroute('**/api/v1/auth/config');
    await page.route('**/api/v1/dashboard/overview*', async (route) => {
        const response = await route.fetch();
        if (!response.ok()) return route.fulfill({ response });
        const body = await response.json() as { capabilities?: Record<string, boolean> };
        body.capabilities = {
            ...body.capabilities,
            can_view_vendor_metrics: fixture.vendorMetrics,
            can_view_issue_metrics: fixture.issueMetrics,
        };
        return route.fulfill({ response, json: body });
    });
    const withoutControls = async (route: Route) => {
        const response = await route.fetch();
        if (fixture.readControls || !response.ok()) return route.fulfill({ response });
        const body = await response.json() as Record<string, unknown>;
        const strip = (user: Record<string, unknown>) => {
            const capabilities = user.me_capabilities as Record<string, unknown> | undefined;
            if (capabilities) capabilities.can_read_controls = false;
            if ('can_read_controls' in user) user.can_read_controls = false;
            for (const key of ['permissions', 'effective_permissions']) {
                if (Array.isArray(user[key])) {
                    user[key] = (user[key] as unknown[]).filter((permission) => !JSON.stringify(permission).includes('controls'));
                }
            }
        };
        // The legacy permission path honours wildcard grants, so the fixture enforces the
        // capability (strict) path and withholds only the Controls read capability.
        if ('strict_capabilities' in body) body.strict_capabilities = true;
        else if (body.user && typeof body.user === 'object') strip(body.user as Record<string, unknown>);
        else strip(body);
        return route.fulfill({ response, json: body });
    };
    await page.route('**/api/v1/auth/me', withoutControls);
    await page.route('**/api/v1/auth/refresh', withoutControls);
    await page.route('**/api/v1/auth/me/capabilities', withoutControls);
    await page.route('**/api/v1/auth/config', withoutControls);
}

for (const theme of THEMES) {
    for (const locale of LOCALES) {
        test(`overview section stacks, Dashboard composition and no horizontal scroll: ${theme} ${locale}`, async ({ croPage: page }) => {
            test.setTimeout(300_000);
            await usePresentation(page, theme, locale);
            const paths = await resolveDetailPaths();

            for (const family of ['risk', 'control', 'kri', 'issue'] as const) {
                await page.setViewportSize(VIEWPORTS[2]);
                await visit(page, paths[family], theme, locale);
                for (const viewport of VIEWPORTS) {
                    const label = `${family} ${theme} ${locale} ${viewport.width}x${viewport.height}`;
                    await page.setViewportSize(viewport);
                    await expectOverviewSectionRhythm(page, family, label);
                    if (family === 'kri') await expectKriLinkedRiskActionVisible(page, label);
                    await expectNoHorizontalScroll(page, label);
                }
            }

            for (const fixture of KPI_FIXTURES) {
                await useKpiFixture(page, fixture);
                await page.setViewportSize(VIEWPORTS[2]);
                await visit(page, '/', theme, locale);
                for (const viewport of VIEWPORTS) {
                    const label = `dashboard ${fixture.cards} KPIs ${theme} ${locale} ${viewport.width}x${viewport.height}`;
                    await page.setViewportSize(viewport);
                    await expectKpiGrid(page, fixture.cards, label);
                    if (fixture.cards === 6) {
                        await expectDashboardKriWidgetPlacement(page, viewport.width, label);
                        await expectReadableFreshness(page, label);
                    }
                    await expectNoHorizontalScroll(page, label);
                }
            }
        });
    }
}
