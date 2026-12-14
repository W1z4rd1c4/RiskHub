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
/** Issues row: from here the summary card is the side column beside the two charts. */
const ISSUES_SIDE_COLUMN_MIN_WIDTH = 1280;
/** Issues summary track minimum (17rem): icon, the longest EN/CS label, a 7-digit count and the chevron. */
const MIN_ISSUE_SUMMARY_TRACK_PX = 272;
/** Issue chart card minimum (16rem): a readable bar axis or pie plus its legend. */
const MIN_ISSUE_CHART_TRACK_PX = 256;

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

/**
 * #183.7: the Issues row (summary, aging chart, severity chart) is a deliberate composition, not
 * three mechanical `lg` thirds: the summary is a side column beside the two charts from `xl`, and
 * stacks above one two-up chart row below it. No track is narrower than its content needs.
 */
async function expectIssuesRowComposition(page: Page, viewportWidth: number, label: string): Promise<void> {
    const [row] = await settledBoxes(page.getByTestId('dashboard-issues-row'));
    const [summary] = await settledBoxes(page.getByTestId('dashboard-issues-summary'));
    const [aging] = await settledBoxes(page.getByTestId('dashboard-issue-aging-card'));
    const [severity] = await settledBoxes(page.getByTestId('dashboard-issue-severity-card'));
    const parts = [['summary', summary], ['aging', aging], ['severity', severity]] as const;
    parts.forEach(([name, box], index) => {
        expectContainedBox(box, row, `${label}: issues ${name} card`);
        for (const [otherName, other] of parts.slice(index + 1)) {
            expect(overlaps(box, other), `${label}: issues ${name}/${otherName} overlap`).toBe(false);
        }
    });
    expect(summary.width, `${label}: issues summary track`).toBeGreaterThanOrEqual(MIN_ISSUE_SUMMARY_TRACK_PX - 1);
    expect(aging.width, `${label}: issue aging track`).toBeGreaterThanOrEqual(MIN_ISSUE_CHART_TRACK_PX - 1);
    expect(severity.width, `${label}: issue severity track`).toBeGreaterThanOrEqual(MIN_ISSUE_CHART_TRACK_PX - 1);
    // The two charts are one comparable pair in every layout.
    expect(Math.abs(aging.top - severity.top), `${label}: issue charts share a row`).toBeLessThanOrEqual(1);
    expect(severity.left, `${label}: severity chart beside the aging chart`).toBeGreaterThanOrEqual(aging.right - 1);
    if (viewportWidth >= ISSUES_SIDE_COLUMN_MIN_WIDTH) {
        expect(aging.left, `${label}: issue charts right of the summary`).toBeGreaterThanOrEqual(summary.right - 1);
        expect(Math.abs(summary.top - aging.top), `${label}: summary column top-aligned with the charts`).toBeLessThanOrEqual(1);
    } else {
        expect(aging.top, `${label}: issue charts stack below the summary`).toBeGreaterThanOrEqual(summary.bottom - 1);
        expect(summary.width, `${label}: stacked summary spans the row`).toBeGreaterThanOrEqual(row.width - 1);
    }
    await expectNoClippedDescendants(page.locator('[data-testid^="issues-summary-"]'), `${label}: issues summary row`);
}

/** Every descendant box stays inside its row and the row does not scroll its own content. */
async function expectNoClippedDescendants(rows: Locator, label: string): Promise<void> {
    await expect.poll(() => rows.count(), { message: `${label}s rendered` }).toBeGreaterThan(0);
    const problems = await rows.evaluateAll((elements) => elements.flatMap((element) => {
        const box = element.getBoundingClientRect();
        const issues: string[] = [];
        if (element.scrollWidth > element.clientWidth + 1) issues.push(`${element.textContent ?? ''} scrolls horizontally`);
        for (const child of Array.from(element.querySelectorAll('*'))) {
            const inner = child.getBoundingClientRect();
            if (inner.width === 0 && inner.height === 0) continue;
            if (inner.left < box.left - 1 || inner.right > box.right + 1 || inner.top < box.top - 1 || inner.bottom > box.bottom + 1) {
                issues.push(`${child.textContent ?? child.tagName} leaves ${element.textContent ?? ''}`);
            }
        }
        return issues;
    }));
    expect(problems, label).toEqual([]);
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
                    if (fixture.issueMetrics) await expectIssuesRowComposition(page, viewport.width, label);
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

/*
 * #183.7 edge content: long EN/CS labels, large formatted values, empty regions and loading, all
 * served through route interception over the real API payloads so the shell, capabilities and
 * schemas stay real. Geometry is presentation-only, so one theme carries this matrix.
 */
const LONG_LABEL: Record<Locale, string> = {
    en: 'Enterprise operational resilience, third-party outsourcing and regulatory reporting oversight',
    cs: 'Řízení provozní odolnosti, externích dodavatelů a dohledu nad regulatorním výkaznictvím skupiny',
};
/** The Risk overview connections row whose count waits for the linked-controls request. */
const MITIGATING_CONTROLS_LABEL: Record<Locale, string> = { en: 'Mitigating Controls', cs: 'Zmírňující kontroly' };
const LONG_EMAIL = 'operational.resilience.oversight@subsidiary-insurance-group.example.com';
const LARGE_COUNT = 1_234_567;

interface OverviewPayload {
    summary: Record<string, unknown> & { controls_by_status: Record<string, number> };
    department_metrics: Array<Record<string, unknown>>;
    gross_distribution: { distribution: unknown[] };
    net_distribution: { distribution: unknown[] };
    control_trends: Array<Record<string, unknown>>;
    risk_trends: Array<Record<string, unknown>>;
    kri_breach_trends: Array<Record<string, unknown>>;
    issue_summary: Record<string, number>;
    issue_aging: { buckets: Array<{ bucket: string; count: number }> };
    issue_severity: { items: Array<{ severity: string; count: number }> };
}

type OverviewEdit = (body: OverviewPayload, locale: Locale) => void;

const DASHBOARD_EDGE_FIXTURES: ReadonlyArray<{ name: string; edit: OverviewEdit }> = [
    {
        name: 'long labels and large values',
        edit: (body, locale) => {
            for (const key of ['total_controls', 'total_risks', 'critical_risks_count', 'total_vendors', 'high_risk_vendors_count']) {
                if (typeof body.summary[key] === 'number') body.summary[key] = LARGE_COUNT;
            }
            body.issue_summary = { open_issues: LARGE_COUNT, overdue_issues: LARGE_COUNT, high_severity_open: LARGE_COUNT, median_days_open: 12_345 };
            body.issue_aging.buckets = body.issue_aging.buckets.map((bucket) => ({ ...bucket, count: LARGE_COUNT }));
            body.issue_severity.items = body.issue_severity.items.map((item) => ({ ...item, count: LARGE_COUNT }));
            body.department_metrics = body.department_metrics.map((metric, index) => ({
                ...metric,
                department_name: `${LONG_LABEL[locale]} ${index + 1}`,
                control_count: LARGE_COUNT,
                risk_count: LARGE_COUNT,
            }));
            body.control_trends = body.control_trends.map((point) => ({ ...point, execution_count: LARGE_COUNT }));
        },
    },
    {
        name: 'empty regions',
        edit: (body) => {
            body.issue_summary = { open_issues: 0, overdue_issues: 0, high_severity_open: 0, median_days_open: 0 };
            body.issue_aging.buckets = body.issue_aging.buckets.map((bucket) => ({ ...bucket, count: 0 }));
            body.issue_severity.items = [];
            body.department_metrics = [];
            body.gross_distribution.distribution = [];
            body.net_distribution.distribution = [];
            body.control_trends = [];
            body.risk_trends = [];
            body.kri_breach_trends = [];
        },
    },
];

async function useOverviewEdit(page: Page, locale: Locale, edit: OverviewEdit): Promise<void> {
    await page.unroute('**/api/v1/dashboard/overview*');
    await page.route('**/api/v1/dashboard/overview*', async (route) => {
        const response = await route.fetch();
        if (!response.ok()) return route.fulfill({ response });
        const body = await response.json() as OverviewPayload;
        edit(body, locale);
        return route.fulfill({ response, json: body });
    });
}

/** Text-bearing content of every section stays inside that section, except inside a scroll region. */
async function expectSectionContentContained(sections: Locator, label: string): Promise<void> {
    const escapes = await sections.evaluateAll((elements) => elements.flatMap((section) => {
        const box = section.getBoundingClientRect();
        if (box.width === 0 || box.height === 0) return [];
        return Array.from(section.querySelectorAll('*')).flatMap((child) => {
            for (let node: Element | null = child; node && node !== section; node = node.parentElement) {
                const style = getComputedStyle(node);
                // A scroll region owns its overflow; visually hidden (`sr-only`) content is clipped away.
                if (node !== child && (style.overflowX === 'auto' || style.overflowX === 'scroll')) return [];
                if (style.position === 'absolute' && (style.clip !== 'auto' || style.clipPath !== 'none')) return [];
            }
            const inner = child.getBoundingClientRect();
            if ((inner.width === 0 && inner.height === 0) || !child.textContent?.trim()) return [];
            return inner.left < box.left - 1 || inner.right > box.right + 1
                ? [`${child.tagName} "${child.textContent.trim().slice(0, 60)}" ${Math.round(inner.left)}-${Math.round(inner.right)} outside ${Math.round(box.left)}-${Math.round(box.right)}`]
                : [];
        });
    }));
    expect(escapes, `${label}: content escapes its section`).toEqual([]);
}

function longDetailEdit(locale: Locale): (body: Record<string, unknown>) => void {
    return (body) => {
        for (const key of ['name', 'description', 'process', 'subprocess', 'category', 'data_source', 'methodology_reference',
            'process_owner_position', 'executor_position', 'output_description', 'report_recipient', 'documentation_location']) {
            if (typeof body[key] === 'string') body[key] = LONG_LABEL[locale];
        }
        for (const key of ['owner', 'control_owner', 'department']) {
            const nested = body[key] as Record<string, unknown> | null | undefined;
            if (!nested || typeof nested !== 'object') continue;
            if (typeof nested.name === 'string') nested.name = LONG_LABEL[locale];
            if (typeof nested.email === 'string') nested.email = LONG_EMAIL;
        }
    };
}

async function useDetailEdit(page: Page, path: string, edit: (body: Record<string, unknown>) => void): Promise<void> {
    const pattern = new RegExp(`/api/v1${path}(?:\\?.*)?$`);
    await page.route(pattern, async (route, request) => {
        if (request.method() !== 'GET') return route.continue();
        const response = await route.fetch();
        if (!response.ok()) return route.fulfill({ response });
        const body = await response.json() as Record<string, unknown>;
        edit(body);
        return route.fulfill({ response, json: body });
    });
}

/** Holds a request until `release()`; the page shows its loading presentation meanwhile. */
async function holdRequests(page: Page, pattern: RegExp): Promise<() => Promise<void>> {
    let open!: () => void;
    const gate = new Promise<void>((resolve) => { open = resolve; });
    await page.route(pattern, async (route) => {
        await gate;
        await route.continue().catch(() => undefined);
    });
    return async () => {
        open();
        await page.unroute(pattern);
    };
}

for (const locale of LOCALES) {
    test(`edge content keeps Dashboard and detail geometry: long labels, large values, empty and loading (${locale})`, async ({ croPage: page }) => {
        test.setTimeout(300_000);
        const theme: Theme = 'riskhub';
        await usePresentation(page, theme, locale);
        const paths = await resolveDetailPaths();

        for (const fixture of DASHBOARD_EDGE_FIXTURES) {
            await useOverviewEdit(page, locale, fixture.edit);
            await page.setViewportSize(VIEWPORTS[2]);
            await visit(page, '/', theme, locale);
            for (const viewport of VIEWPORTS) {
                const label = `dashboard ${fixture.name} ${locale} ${viewport.width}x${viewport.height}`;
                await page.setViewportSize(viewport);
                await expectKpiGrid(page, 6, label);
                await expectIssuesRowComposition(page, viewport.width, label);
                await expectSectionContentContained(page.getByRole('main').locator('section'), label);
                await expectNoHorizontalScroll(page, label);
            }
        }
        await page.unroute('**/api/v1/dashboard/overview*');

        // Loading: the page-level state stands in for the overview; it shows no number at all.
        await page.setViewportSize(VIEWPORTS[0]);
        const releaseOverview = await holdRequests(page, /\/api\/v1\/dashboard\/overview/);
        await page.goto('/');
        const main = page.getByRole('main');
        await expect(main.getByRole('status')).toBeVisible();
        await expect(page.getByTestId('dashboard-stat-grid')).toHaveCount(0);
        expect(await main.innerText(), 'dashboard loading: no fabricated value').not.toMatch(/\d/);
        await expectNoHorizontalScroll(page, `dashboard loading ${locale}`);
        await releaseOverview();
        await expect(page.getByTestId('dashboard-stat-grid')).toBeVisible();

        for (const family of ['risk', 'control'] as const) {
            const apiPath = paths[family];
            const sidecar = family === 'risk' ? new RegExp(`/api/v1${apiPath}/(?:controls|vendors)(?:\\?.*)?$`) : new RegExp(`/api/v1${apiPath}/risks(?:\\?.*)?$`);

            // Long labels and empty related regions.
            await useDetailEdit(page, apiPath, longDetailEdit(locale));
            await page.route(sidecar, (route, request) => (request.method() === 'GET' ? route.fulfill({ json: [] }) : route.continue()));
            await page.setViewportSize(VIEWPORTS[2]);
            await visit(page, paths[family], theme, locale);
            await expect(page.getByRole('heading', { level: 1 })).toContainText(LONG_LABEL[locale].slice(0, 20));
            for (const viewport of VIEWPORTS) {
                const label = `${family} long labels, empty related ${locale} ${viewport.width}x${viewport.height}`;
                await page.setViewportSize(viewport);
                await expectOverviewSectionRhythm(page, family, label);
                await expectSectionContentContained(page.getByTestId(OVERVIEW_STACK_TEST_IDS[family]).locator(':scope > *'), label);
                await expectNoHorizontalScroll(page, label);
            }
            await page.unroute(sidecar);

            // Loading related records: the stack keeps its rhythm and shows no placeholder zero.
            const releaseSidecar = await holdRequests(page, sidecar);
            await page.setViewportSize(VIEWPORTS[0]);
            await page.goto(paths[family]);
            const stack = page.getByTestId(OVERVIEW_STACK_TEST_IDS[family]);
            await expect(stack).toBeVisible();
            await expect(stack.getByRole('status').first()).toBeVisible();
            const pendingCount = family === 'risk'
                ? stack.getByText(MITIGATING_CONTROLS_LABEL[locale], { exact: true }).first().locator('xpath=following-sibling::*[1]')
                : page.getByTestId('control-linked-risk-count');
            await expect(pendingCount, `${family} loading: pending related count`).toHaveText('—');
            await expectOverviewSectionRhythm(page, family, `${family} loading related ${locale}`);
            await expectNoHorizontalScroll(page, `${family} loading related ${locale}`);
            await releaseSidecar();
            await page.unroute(new RegExp(`/api/v1${apiPath}(?:\\?.*)?$`));
        }
    });
}
