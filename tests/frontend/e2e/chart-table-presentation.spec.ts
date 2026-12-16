import type { Locator, Page } from '@playwright/test';

import { expect, test } from './fixtures/auth.fixture';
import { getKRIByMetricName } from './helpers/api-auth';
import { expectLocale } from './helpers/presentation';
import { waitForDataLoad } from './helpers/wait';

/**
 * #190 rendered chart and table presentation on the real Dashboard and KRI history.
 *
 * Charts are driven through the real overview payload with zero, few and many points and large
 * values (route interception) in English and Czech (long translated legend labels), then measured:
 * annotations (axis ticks, reference labels, legend items) render at exactly the 12px chart
 * annotation role and stay inside their chart, comparable charts in one row align their header,
 * plot and legend top edges, the frame never scrolls horizontally, and the visually hidden
 * data table still carries exactly the values that were served. The Dashboard departments table
 * and both Risk register densities share header typography and native semantics. The register
 * remembers the chosen cell spacing on reload in the same tab.
 */
const LOCALES = ['en', 'cs'] as const;
const VIEWPORTS = [
    { width: 1024, height: 800 },
    { width: 1440, height: 900 },
] as const;
type Locale = (typeof LOCALES)[number];

const CHART_ANNOTATION_PX = 12;
/**
 * Aging buckets are backend range codes (`0-7`, `8-30`, `31-60`, `61+`), not translated labels;
 * "many" widens the set. Translated (long CS) labels reach the charts through the legends: issue
 * severity and the control category breakdown, both checked in both locales.
 */
const BUCKETS = ['0-7', '8-30', '31-60', '61-90', '91-180', '181-365', '366+'];

interface OverviewPayload {
    control_trends: Array<{ period: string; execution_count: number }>;
    risk_trends: Array<{ period: string; total_new: number; critical_new: number }>;
    kri_breach_trends: Array<{ period: string; total_entries: number; breached_entries: number }>;
    issue_aging: { buckets: Array<{ bucket: string; count: number }> };
    issue_severity: { items: Array<{ severity: string; count: number }> };
}

const weeks = (count: number) => Array.from({ length: count }, (_, index) => `2026-W${String(index + 1).padStart(2, '0')}`);

const CASES: ReadonlyArray<{ name: 'zero' | 'few' | 'many'; edit: (body: OverviewPayload) => void }> = [
    {
        name: 'zero',
        edit: (body) => {
            body.control_trends = [];
            body.risk_trends = [];
            body.kri_breach_trends = [];
            body.issue_aging.buckets = body.issue_aging.buckets.map((bucket) => ({ ...bucket, count: 0 }));
            body.issue_severity.items = [];
        },
    },
    {
        name: 'few',
        edit: (body) => {
            body.control_trends = weeks(2).map((period, index) => ({ period, execution_count: index + 3 }));
            body.risk_trends = weeks(2).map((period, index) => ({ period, total_new: index + 4, critical_new: index }));
            body.kri_breach_trends = weeks(2).map((period, index) => ({ period, total_entries: index + 6, breached_entries: index + 1 }));
            body.issue_aging.buckets = BUCKETS.slice(0, 2).map((bucket, index) => ({ bucket, count: index + 2 }));
            body.issue_severity.items = [{ severity: 'low', count: 1 }, { severity: 'critical', count: 4 }];
        },
    },
    {
        name: 'many',
        edit: (body) => {
            body.control_trends = weeks(36).map((period, index) => ({ period, execution_count: 1_234_000 + index * 17 }));
            body.risk_trends = weeks(36).map((period, index) => ({ period, total_new: 98_000 + index, critical_new: 12_000 + index }));
            body.kri_breach_trends = weeks(36).map((period, index) => ({ period, total_entries: 54_321 + index, breached_entries: 4_321 + index }));
            body.issue_aging.buckets = BUCKETS.map((bucket, index) => ({ bucket, count: 1_234_567 + index }));
            body.issue_severity.items = ['low', 'medium', 'high', 'critical'].map((severity, index) => ({ severity, count: 2_345_678 + index }));
        },
    },
];

/** Charts whose served series the checks compare against the frame's data table (row header, digits). */
const SERIES: ReadonlyArray<{ testId: string; rows: (body: OverviewPayload) => Array<[string, number]> }> = [
    { testId: 'control-trend-chart', rows: (body) => body.control_trends.map((point) => [point.period, point.execution_count]) },
    { testId: 'issue-aging-chart', rows: (body) => body.issue_aging.buckets.map((bucket) => [bucket.bucket, bucket.count]) },
];

async function serveOverview(page: Page, edit: (body: OverviewPayload) => void): Promise<{ served: () => OverviewPayload }> {
    let served: OverviewPayload | null = null;
    await page.unroute('**/api/v1/dashboard/overview*');
    await page.route('**/api/v1/dashboard/overview*', async (route) => {
        const response = await route.fetch();
        if (!response.ok()) return route.fulfill({ response });
        const body = await response.json() as OverviewPayload;
        edit(body);
        served = body;
        return route.fulfill({ response, json: body });
    });
    return {
        served: () => {
            expect(served, 'overview served').not.toBeNull();
            return served!;
        },
    };
}

async function usePresentation(page: Page, locale: Locale): Promise<void> {
    await page.route('**/api/v1/preferences', async (route, request) => {
        if (request.method() !== 'GET') return route.continue();
        return route.fulfill({ json: { theme: 'riskhub', language: locale } });
    });
    await page.addInitScript((value) => {
        localStorage.setItem('riskhub-theme', 'riskhub');
        localStorage.setItem('riskhub-language', value);
    }, locale);
}

async function visit(page: Page, path: string, locale: Locale): Promise<void> {
    await page.goto(path);
    await page.waitForLoadState('networkidle');
    await waitForDataLoad(page, 30_000);
    await expectLocale(page, locale);
}

/** Annotation text inside one rendered chart: size, containment and no horizontal scroll. */
async function expectReadableContainedAnnotations(frame: Locator, label: string): Promise<void> {
    await frame.scrollIntoViewIfNeeded();
    await expect(frame.locator('svg.recharts-surface').first(), `${label}: plot rendered`).toBeVisible();
    // Recharts lays out ticks after the container measures; wait until they exist.
    await expect.poll(() => frame.locator('svg.recharts-surface text, [data-chart-legend] li').count(), { message: `${label}: annotations rendered` })
        .toBeGreaterThan(0);
    const report = await frame.evaluate((figure, annotationPx) => {
        const figureBox = figure.getBoundingClientRect();
        const svg = figure.querySelector('svg.recharts-surface');
        const svgBox = svg?.getBoundingClientRect();
        const problems: string[] = [];
        if (figure.scrollWidth > figure.clientWidth + 1) problems.push(`frame scrolls ${figure.scrollWidth} > ${figure.clientWidth}`);
        const annotations = Array.from(figure.querySelectorAll('svg.recharts-surface text'));
        for (const text of annotations) {
            const box = text.getBoundingClientRect();
            if (box.width === 0) continue;
            const size = Number.parseFloat(getComputedStyle(text).fontSize);
            if (size !== annotationPx) problems.push(`"${text.textContent}" ${size}px`);
            if (svgBox && (box.left < svgBox.left - 1 || box.right > svgBox.right + 1 || box.top < svgBox.top - 1 || box.bottom > svgBox.bottom + 1)) {
                problems.push(`"${text.textContent}" clipped by the plot (${Math.round(box.left)}-${Math.round(box.right)} in ${Math.round(svgBox.left)}-${Math.round(svgBox.right)})`);
            }
        }
        for (const item of Array.from(figure.querySelectorAll('[data-chart-legend] li'))) {
            const box = item.getBoundingClientRect();
            const size = Number.parseFloat(getComputedStyle(item).fontSize);
            if (size !== annotationPx) problems.push(`legend "${item.textContent}" ${size}px`);
            if (box.left < figureBox.left - 1 || box.right > figureBox.right + 1) problems.push(`legend "${item.textContent}" leaves the frame`);
            if (item.scrollWidth > item.clientWidth + 1) problems.push(`legend "${item.textContent}" clipped`);
        }
        return { problems, annotations: annotations.length };
    }, CHART_ANNOTATION_PX);
    expect(report.problems, `${label}: chart annotations`).toEqual([]);
}

/**
 * Comparable charts that share one row (#190 c3) start their header, plot and legend on one line.
 * The header is the nearest heading outside the figure (CardHeader title or the mini-chart title).
 */
const CHART_ROWS: ReadonlyArray<{ testIds: readonly string[]; legends: boolean }> = [
    { testIds: ['issue-aging-chart', 'issue-severity-chart'], legends: false },
    { testIds: ['risk-trend-chart', 'kri-breach-history-chart'], legends: true },
    { testIds: ['control-breakdown-status', 'control-breakdown-form', 'control-breakdown-frequency'], legends: true },
];

async function expectAlignedChartRow(page: Page, testIds: readonly string[], legends: boolean, label: string): Promise<void> {
    const edges = await page.evaluate((ids) => ids.map((id) => {
        const figure = document.querySelector(`figure[data-testid="${id}"]`);
        if (!figure?.querySelector('svg.recharts-surface')) return null;
        let header: Element | null = null;
        for (let node = figure.parentElement; node && !header; node = node.parentElement) {
            header = Array.from(node.querySelectorAll('h2, h3')).find((heading) => !figure.contains(heading)) ?? null;
        }
        const top = (element: Element | null | undefined) => (element ? Math.round(element.getBoundingClientRect().top) : null);
        return {
            id,
            header: top(header),
            plot: top(figure.querySelector('svg.recharts-surface')),
            legend: top(figure.querySelector('[data-chart-legend]')),
        };
    }), testIds);
    const rendered = edges.filter((edge): edge is NonNullable<typeof edge> => edge !== null);
    // Every chart of the row plots data in the few/many fixtures, so the comparison never silently skips.
    expect(rendered.map((edge) => edge.id), `${label}: every chart of the row is plotted`).toEqual([...testIds]);
    const checked: ReadonlyArray<'header' | 'plot' | 'legend'> = legends ? ['header', 'plot', 'legend'] : ['header', 'plot'];
    for (const edge of checked) {
        const tops = rendered.map((entry) => entry[edge]);
        expect(tops.every((value) => value !== null), `${label}: every chart has a ${edge}`).toBe(true);
        const spread = Math.max(...(tops as number[])) - Math.min(...(tops as number[]));
        expect(spread, `${label}: ${edge} top edges align (${JSON.stringify(rendered)})`).toBeLessThanOrEqual(1);
    }
}

/** The frame's visually hidden data table carries exactly the served rows (header text + digits). */
async function expectServedData(frame: Locator, expected: Array<[string, number]>, label: string): Promise<void> {
    const rows = await frame.locator('table tbody tr').evaluateAll((elements) => elements.map((row) => [
        row.querySelector('th')?.textContent?.trim() ?? '',
        (row.querySelector('td')?.textContent ?? '').replace(/\D/g, ''),
    ]));
    expect(rows, `${label}: plotted data unchanged`).toEqual(expected.map(([header, value]) => [header, String(value)]));
}

async function cellPadding(cell: Locator): Promise<{ x: number; y: number }> {
    return cell.evaluate((element) => {
        const style = getComputedStyle(element);
        return { x: Number.parseFloat(style.paddingLeft), y: Number.parseFloat(style.paddingTop) };
    });
}

async function headerRecipe(header: Locator): Promise<{ size: number; weight: number; transform: string }> {
    return header.evaluate((element) => {
        const style = getComputedStyle(element);
        return { size: Number.parseFloat(style.fontSize), weight: Number.parseInt(style.fontWeight, 10), transform: style.textTransform };
    });
}

for (const locale of LOCALES) {
    test(`Dashboard charts keep annotations readable, contained and data unchanged (${locale})`, async ({ croPage: page }) => {
        test.setTimeout(240_000);
        await usePresentation(page, locale);
        for (const fixture of CASES) {
            const overview = await serveOverview(page, fixture.edit);
            await page.setViewportSize(VIEWPORTS[1]);
            await visit(page, '/', locale);
            const body = overview.served();
            for (const viewport of VIEWPORTS) {
                const label = `${fixture.name} ${locale} ${viewport.width}`;
                await page.setViewportSize(viewport);
                if (fixture.name === 'zero') {
                    for (const testId of ['control-trend-chart', 'issue-aging-chart', 'issue-severity-chart']) {
                        const frame = page.getByTestId(testId);
                        await expect(frame, `${label}: ${testId} empty state`).toBeVisible();
                        await expect(frame.locator('svg.recharts-surface'), `${label}: ${testId} draws no empty plot`).toHaveCount(0);
                        expect(await frame.innerText(), `${label}: ${testId} invents no value`).not.toMatch(/\d/);
                    }
                    continue;
                }
                for (const series of SERIES) {
                    const frame = page.getByTestId(series.testId);
                    await expectReadableContainedAnnotations(frame, `${label} ${series.testId}`);
                    await expectServedData(frame, series.rows(body), `${label} ${series.testId}`);
                }
                const severity = page.getByTestId('issue-severity-chart');
                await expectReadableContainedAnnotations(severity, `${label} issue-severity-chart`);
                await expect(severity.locator('[data-chart-legend] li')).toHaveCount(body.issue_severity.items.length);
                for (const testId of ['risk-trend-chart', 'kri-breach-history-chart']) {
                    const frame = page.getByTestId(testId);
                    if (await frame.count()) await expectReadableContainedAnnotations(frame, `${label} ${testId}`);
                }
                await expectReadableContainedAnnotations(page.getByTestId('control-breakdown-status'), `${label} control-breakdown-status`);
                for (const row of CHART_ROWS) {
                    await expectAlignedChartRow(page, row.testIds, row.legends, `${label} ${row.testIds.join(' / ')}`);
                }
            }
        }
    });
}

test('KRI history chart draws ticks and threshold labels in the annotation role', async ({ croPage: page }) => {
    const kri = await getKRIByMetricName('E2E-KRI-004 Fraud Detection Rate');
    expect(kri?.id, 'KRI fixture').toBeTruthy();
    await usePresentation(page, 'en');
    await page.setViewportSize(VIEWPORTS[0]);
    await visit(page, `/kris/${kri!.id}?tab=history`, 'en');
    const chart = page.getByTestId('history-trend-chart');
    await expect(chart).toBeVisible();
    if (await chart.locator('svg.recharts-surface').count() === 0) {
        // No recorded history in this fixture: the frame is the one shared empty state.
        expect(await chart.innerText()).not.toMatch(/\d/);
        return;
    }
    await expectReadableContainedAnnotations(chart, 'KRI history 1024');
    const sizes = await chart.locator('svg.recharts-surface text')
        .evaluateAll((elements) => elements.map((element) => Number.parseFloat(getComputedStyle(element).fontSize)));
    expect(new Set(sizes), 'KRI history annotations share the role size').toEqual(new Set([CHART_ANNOTATION_PX]));
});

test('contextual and register tables share the header recipe in both register densities', async ({ croPage: page }) => {
    await usePresentation(page, 'en');
    await page.setViewportSize(VIEWPORTS[1]);

    await visit(page, '/', 'en');
    const departments = page.locator('#dashboard-departments').getByRole('table');
    await expect(departments).toBeVisible();
    const compactHeader = departments.getByRole('columnheader').first();
    await expect(compactHeader, 'sortable header keeps aria-sort').toHaveAttribute('aria-sort', /ascending|descending|none/);
    const compactCell = departments.getByRole('row').nth(1).getByRole('cell').first();
    const compact = { header: await headerRecipe(compactHeader), padding: await cellPadding(compactCell) };

    await visit(page, '/risks', 'en');
    const register = page.getByRole('main').getByRole('table').first();
    await expect(register).toBeVisible();
    const registerHeader = register.getByRole('columnheader').nth(1);
    const registerCell = register.getByRole('row').nth(1).getByRole('cell').nth(1);
    const registerPresentation = { header: await headerRecipe(registerHeader), padding: await cellPadding(registerCell) };

    expect(compact.header, 'one header recipe').toEqual(registerPresentation.header);
    expect(compact.header).toEqual({ size: 12, weight: 700, transform: 'uppercase' });
    expect(compact.padding, 'compact contextual cell (px-4 py-3)').toEqual({ x: 16, y: 12 });
    const density = page.getByRole('button', { name: 'Compact rows', exact: true });
    await expect(density).toHaveAttribute('aria-pressed', 'true');
    expect(registerPresentation.padding, 'compact register cell (p-2.5)').toEqual({ x: 10, y: 10 });

    await density.click();
    await expect(density).toHaveAttribute('aria-pressed', 'false');
    expect(await headerRecipe(registerHeader)).toEqual(compact.header);
    expect(await cellPadding(registerCell), 'roomier register cell (px-6 py-4)').toEqual({ x: 24, y: 16 });

    await page.reload();
    await expect(density).toHaveAttribute('aria-pressed', 'false');
    await expect(registerCell).toBeVisible();
    expect(await cellPadding(registerCell)).toEqual({ x: 24, y: 16 });
});
