import type { Locator, Page } from '@playwright/test';

import { expect, test } from './fixtures/auth.fixture';
import { getApiBaseUrl, getControlByName, getDemoToken, getKRIByMetricName } from './helpers/api-auth';
import { expectPresentation, LOCALES, THEMES, withPresentation, type Locale, type Presentation } from './helpers/presentation';
import { measureRenderedContrast } from './helpers/renderedContrast';
import { waitForDataLoad } from './helpers/wait';

/**
 * #188 evidence: the same linked Risk rendered as a compact RelatedRecordSummary (Control →
 * mitigated risks) and as the expanded summary (KRI → linked risk), active and archived, in
 * RiskHub/light/dark × EN/CS at the #182 desktop viewports (1024×600, 1280×720, 1440×900 and
 * 1920×1080). Per context, state and viewport:
 *
 *  - content: the business identifier, the full title, the metadata and the description render
 *    in both contexts, untruncated (no clamp or ellipsis on the identity);
 *  - identity (D1): the identifier is its own element outside the title heading and the card
 *    action's accessible description; the action is named by the title alone;
 *  - geometry: a deliberately long identifier and title plus several badges wrap inside the card
 *    (no text, badge or control leaves the card box, the badges and identity blocks never overlap)
 *    and the document has no horizontal overflow;
 *  - contrast: the rendered text colour against the composited card background meets 4.5:1;
 *  - status meaning: an archived record states the localized archived status as a neutral badge,
 *    is not dimmed (every ancestor renders at opacity 1) and keeps its enabled action, while the
 *    link effectiveness keeps its own success tone;
 *  - keyboard: Tab reaches the card's one action with a visible focus ring; Enter opens the risk
 *    quick view (compact) or the risk (expanded);
 *  - hover (C1-P2): only a summary with an action takes the interactive hover surface (the
 *    `--glass-hover` token); the static section card that hosts it keeps its background.
 */

/** #182 desktop viewports: the 1024px floor at a short height, then the common desktop sizes. */
const VIEWPORTS = [
    { width: 1024, height: 600 },
    { width: 1280, height: 720 },
    { width: 1440, height: 900 },
    { width: 1920, height: 1080 },
] as const;
/** The viewport each page is first rendered and read at, before the viewport sweep. */
const INITIAL_VIEWPORT = VIEWPORTS[2];

const FIXTURE_CONTROL = 'E2E-CTRL-001 Motor UW Pricing Validation';
const FIXTURE_KRI = 'E2E-KRI-004 Fraud Detection Rate';

/** A record built to stress wrapping: an unbroken identifier and a long multi-clause title. */
const RECORD = {
    code: 'UIC188-LINKED-RISK-IDENTIFIER-WITHOUT-ANY-BREAK-OPPORTUNITY-000042',
    name: 'Concentration of critical claims-handling workloads on a single cloud provider without a tested exit plan across regions',
    process: 'Claims handling and settlement operations across all regional branches',
    description: 'The insurer depends on one hyperscaler for claims intake, fraud scoring and payment release; an outage or contractual exit would halt settlement for every line of business.',
    notes: 'Quarterly failover drill evidence reviewed by the second line.',
} as const;

const COPY: Record<Locale, { archived: string; effectiveness: string; action: string; risk: string }> = {
    en: { archived: 'Archived', effectiveness: 'High', action: 'View complete risk analysis', risk: 'Risk' },
    cs: { archived: 'Archivované', effectiveness: 'Vysoká', action: 'Zobrazit kompletní analýzu rizika', risk: 'Riziko' },
};

interface Fixture {
    controlId: number;
    kriId: number;
    riskId: number;
}

async function loadFixture(): Promise<Fixture> {
    const control = await getControlByName(FIXTURE_CONTROL);
    const kri = await getKRIByMetricName(FIXTURE_KRI);
    expect(control?.id, FIXTURE_CONTROL).toBeTruthy();
    expect(kri?.id, FIXTURE_KRI).toBeTruthy();
    const token = await getDemoToken({ email: 'risk.manager@riskhub.local', fallbackUserIds: [3] });
    const response = await fetch(`${getApiBaseUrl()}/api/v1/kris/${kri!.id}`, {
        headers: { Authorization: `Bearer ${token}` },
    });
    expect(response.ok, 'KRI fixture detail').toBe(true);
    const detail = await response.json() as { risk_id?: number | null };
    expect(detail.risk_id, 'KRI fixture has a linked risk').toBeTruthy();
    return { controlId: control!.id, kriId: kri!.id, riskId: detail.risk_id! };
}

/** Serves the same linked Risk to the Control's linked risks and to the KRI's risk lookup. */
async function serveRecord(page: Page, fixture: Fixture, archived: boolean): Promise<void> {
    const controlRisks = `**/api/v1/controls/${fixture.controlId}/risks`;
    const riskDetail = `**/api/v1/risks/${fixture.riskId}`;
    await page.unroute(controlRisks);
    await page.unroute(riskDetail);
    await page.route(controlRisks, async (route, request) => {
        if (request.method() !== 'GET') return route.continue();
        return route.fulfill({
            json: [{
                id: 188_001,
                control_id: fixture.controlId,
                risk_id: fixture.riskId,
                effectiveness: 'high',
                notes: RECORD.notes,
                created_at: '2026-12-01T00:00:00Z',
                risk: {
                    id: fixture.riskId,
                    name: RECORD.name,
                    risk_id_code: RECORD.code,
                    process: RECORD.process,
                    description: RECORD.description,
                    status: 'active',
                    is_archived: archived,
                },
            }],
        });
    });
    await page.route(riskDetail, async (route, request) => {
        if (request.method() !== 'GET') return route.continue();
        const response = await route.fetch();
        const risk = await response.json() as Record<string, unknown>;
        return route.fulfill({
            response,
            json: {
                ...risk,
                name: RECORD.name,
                risk_id_code: RECORD.code,
                process: RECORD.process,
                description: RECORD.description,
                // Lifecycle is `is_archived`; `status` stays the risk's own (active/emerging).
                is_archived: archived,
                archived_at: archived ? '2026-12-01T00:00:00Z' : null,
            },
        });
    });
}

async function visit(page: Page, path: string, presentation: Presentation): Promise<void> {
    await page.goto(path);
    await page.waitForLoadState('networkidle');
    await waitForDataLoad(page, 30_000);
    await expectPresentation(page, presentation);
    await settle(page);
}

async function settle(page: Page): Promise<void> {
    await page.getByRole('main').evaluate(async (main) => {
        await Promise.all(main.getAnimations({ subtree: true })
            .filter((animation) => animation.effect?.getComputedTiming().iterations !== Infinity)
            .map((animation) => animation.finished.catch(() => undefined)));
    });
}

function summaryOf(page: Page): Locator {
    return page.getByRole('article').filter({ has: page.getByRole('heading', { name: new RegExp(RECORD.name) }) });
}

async function resolveToken(page: Page, value: string): Promise<string> {
    return page.evaluate((cssValue) => {
        const probe = document.createElement('div');
        probe.style.backgroundColor = cssValue;
        document.body.append(probe);
        const resolved = getComputedStyle(probe).backgroundColor;
        probe.remove();
        return resolved;
    }, value);
}

const backgroundOf = (element: Locator) => element.evaluate((node) => getComputedStyle(node).backgroundColor);

/**
 * C1-P2: an action summary takes the interactive hover surface; a static card does not. The pointer
 * rests inside the card's own padding, clear of its rounded corner, so it never lands on a nested control.
 */
async function expectHoverAffordance(page: Page, card: Locator, interactive: boolean, label: string): Promise<void> {
    await page.mouse.move(0, 0);
    await expect.poll(() => card.evaluate((node) => node.matches(':hover'))).toBe(false);
    const resting = await backgroundOf(card);
    await card.hover({ position: { x: 10, y: 10 } });
    await expect.poll(() => card.evaluate((node) => node.matches(':hover')), { message: `${label}: hovered` }).toBe(true);
    if (interactive) {
        const hoverSurface = await resolveToken(page, 'hsl(var(--glass-hover))');
        expect(hoverSurface, `${label}: the hover token differs from the resting surface`).not.toBe(resting);
        await expect.poll(() => backgroundOf(card), { message: `${label}: hover surface` }).toBe(hoverSurface);
    } else {
        await settle(page);
        expect(await backgroundOf(card), `${label}: no hover surface`).toBe(resting);
    }
    await page.mouse.move(0, 0);
}

/** D1 (#185/#188): the business identifier is its own element, outside the title heading. */
function identifierOf(summary: Locator): Locator {
    return summary.locator('[data-slot="related-record-identifier"]');
}

/** The record's identity and status as rendered, for the compact/expanded comparison. */
async function readIdentity(summary: Locator): Promise<{ heading: string; identifier: string; variant: string | null; archived: string | null }> {
    const heading = (await summary.getByRole('heading').first().textContent())?.replace(/\s+/g, ' ').trim() ?? '';
    const identifier = (await identifierOf(summary).textContent())?.trim() ?? '';
    return {
        heading,
        identifier,
        variant: await summary.getAttribute('data-related-record'),
        archived: await summary.getAttribute('data-archived'),
    };
}

async function expectContent(summary: Locator, copy: (typeof COPY)[Locale], expanded: boolean): Promise<void> {
    await expect(summary).toBeVisible();
    const heading = summary.getByRole('heading').first();
    const identifier = identifierOf(summary);
    await expect(identifier).toHaveText(RECORD.code);
    await expect(heading).toHaveText(RECORD.name);
    await expect(heading).not.toContainText(RECORD.code);
    await expect(summary.getByText(copy.risk, { exact: true })).toBeVisible();
    await expect(summary.getByRole('definition').filter({ hasText: RECORD.process })).toBeVisible();
    await expect(summary.getByText(RECORD.description)).toBeVisible();
    if (expanded) {
        await expect(summary.getByRole('link')).toContainText(copy.action);
    } else {
        await expect(summary.getByText(RECORD.notes, { exact: false })).toBeVisible();
        const effectiveness = summary.getByRole('definition').getByText(copy.effectiveness, { exact: true });
        await expect(effectiveness).toHaveAttribute('data-tone', 'success');
    }
    // The identity is never clamped or ellipsised: the identifier and heading show their whole text.
    for (const part of [identifier, heading]) {
        const clipped = await part.evaluate((element) => {
            const style = getComputedStyle(element);
            return element.scrollHeight > element.clientHeight + 1
                || element.scrollWidth > element.clientWidth + 1
                || style.textOverflow === 'ellipsis'
                || (style.webkitLineClamp !== '' && style.webkitLineClamp !== 'none');
        });
        expect(clipped, 'identity is not truncated').toBe(false);
    }
}

async function expectStatus(summary: Locator, copy: (typeof COPY)[Locale], archived: boolean): Promise<void> {
    const status = summary.getByText(copy.archived, { exact: true });
    if (archived) {
        await expect(summary).toHaveAttribute('data-archived', 'true');
        await expect(status).toBeVisible();
        await expect(status).toHaveAttribute('data-tone', 'neutral');
    } else {
        await expect(summary).not.toHaveAttribute('data-archived', 'true');
        await expect(status).toHaveCount(0);
    }
    // Archived is not disabled: the summary's one action stays enabled.
    const action = summary.locator('a, button').first();
    await expect(action).toBeEnabled();
    expect(await action.getAttribute('aria-disabled')).toBeNull();
    const opacity = await summary.getByRole('heading').first().evaluate((element) => {
        let product = 1;
        for (let node: Element | null = element; node; node = node.parentElement) {
            product *= Number.parseFloat(getComputedStyle(node).opacity);
        }
        return product;
    });
    expect(opacity, 'the summary is never dimmed').toBe(1);
}

async function expectGeometry(summary: Locator, label: string): Promise<void> {
    const report = await summary.evaluate((root) => {
        const card = root.getBoundingClientRect();
        const outside: string[] = [];
        const visible = (element: Element) => {
            const rect = element.getBoundingClientRect();
            return rect.width > 0 && rect.height > 0 && element.closest('.sr-only') === null;
        };
        for (const element of Array.from(root.querySelectorAll('h3, h4, p, dt, dd, span, a, button, svg'))) {
            if (!visible(element)) continue;
            const rect = element.getBoundingClientRect();
            if (rect.left < card.left - 1 || rect.right > card.right + 1 || rect.bottom > card.bottom + 1) {
                outside.push(`${element.tagName.toLowerCase()} "${(element.textContent ?? '').trim().slice(0, 40)}"`);
            }
        }
        const overlaps: string[] = [];
        const intersects = (a: DOMRect, b: DOMRect) => a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
        const badges = Array.from(root.querySelectorAll('[data-tone]')).filter(visible);
        for (let i = 0; i < badges.length; i += 1) {
            for (let j = i + 1; j < badges.length; j += 1) {
                if (intersects(badges[i].getBoundingClientRect(), badges[j].getBoundingClientRect())) {
                    overlaps.push(`${badges[i].textContent} × ${badges[j].textContent}`);
                }
            }
        }
        const heading = root.querySelector('h3, h4');
        const identifier = root.querySelector('[data-slot="related-record-identifier"]');
        const blocks = [identifier, heading, ...Array.from(root.querySelectorAll('dl > div')), ...badges]
            .filter((element): element is Element => element !== null && visible(element));
        for (let i = 0; i < blocks.length; i += 1) {
            for (let j = i + 1; j < blocks.length; j += 1) {
                if (blocks[i].contains(blocks[j]) || blocks[j].contains(blocks[i])) continue;
                if (intersects(blocks[i].getBoundingClientRect(), blocks[j].getBoundingClientRect())) {
                    overlaps.push(`${blocks[i].tagName.toLowerCase()} × ${blocks[j].tagName.toLowerCase()} "${(blocks[j].textContent ?? '').trim().slice(0, 30)}"`);
                }
            }
        }
        return {
            outside,
            overlaps,
            headingLines: heading ? Math.round(heading.getBoundingClientRect().height / Number.parseFloat(getComputedStyle(heading).lineHeight)) : 0,
            documentOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        };
    });
    expect(report.outside, `${label}: content stays inside the card`).toEqual([]);
    expect(report.overlaps, `${label}: badges and identity blocks never overlap`).toEqual([]);
    expect(report.headingLines, `${label}: the long identity wraps instead of overflowing`).toBeGreaterThan(1);
    expect(report.documentOverflow, `${label}: no document-level horizontal overflow`).toBeLessThanOrEqual(0);
}

async function expectTextContrast(summary: Locator, label: string): Promise<void> {
    const targets = summary.locator('h3, h4, h3 > a, h3 > button, h4 > a, h4 > button, p, dt, dd, [data-tone], a span');
    const count = await targets.count();
    expect(count, `${label}: text targets`).toBeGreaterThan(5);
    for (let index = 0; index < count; index += 1) {
        const target = targets.nth(index);
        if (!await target.isVisible()) continue;
        const hasText = await target.evaluate((element) => Array.from(element.childNodes)
            .some((node) => node.nodeType === Node.TEXT_NODE && (node.textContent ?? '').trim().length > 0));
        if (!hasText) continue;
        const sample = await target.evaluate(measureRenderedContrast);
        const text = ((await target.textContent()) ?? '').trim().slice(0, 40);
        expect(sample.ratio, `${label}: "${text}" contrast`).toBeGreaterThanOrEqual(4.5);
    }
}

async function tabTo(page: Page, target: Locator, label: string): Promise<void> {
    await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    for (let presses = 0; presses < 120; presses += 1) {
        await page.keyboard.press('Tab');
        if (await target.evaluate((element) => document.activeElement === element)) break;
    }
    await expect(target, `${label}: Tab reaches the action`).toBeFocused();
    expect(await target.evaluate((element) => element.matches(':focus-visible')), `${label}: focus-visible`).toBe(true);
    await expect.poll(
        () => target.evaluate((element) => getComputedStyle(element).boxShadow),
        { message: `${label}: visible focus ring` },
    ).not.toBe('none');
}

test.describe('Related-record summaries (#188)', { tag: '@ui-related-records' }, () => {
    test.describe.configure({ mode: 'parallel' });

    for (const theme of THEMES) {
        for (const locale of LOCALES) {
            test(`same linked Risk, compact and expanded, active and archived: ${theme} ${locale}`, async ({ riskManagerPage: page }) => {
                test.setTimeout(240_000);
                const presentation: Presentation = { theme, locale };
                const copy = COPY[locale];
                const fixture = await loadFixture();
                await withPresentation(page, presentation);

                for (const archived of [false, true]) {
                    await serveRecord(page, fixture, archived);
                    const state = archived ? 'archived' : 'active';

                    await page.setViewportSize(INITIAL_VIEWPORT);
                    await visit(page, `/controls/${fixture.controlId}`, presentation);
                    const compact = summaryOf(page);
                    await expect(compact).toHaveAttribute('data-related-record', 'compact');
                    const compactIdentity = await readIdentity(compact);
                    for (const viewport of VIEWPORTS) {
                        await page.setViewportSize(viewport);
                        await settle(page);
                        const label = `compact ${state} ${theme}/${locale} @${viewport.width}`;
                        await expectContent(compact, copy, false);
                        await expectStatus(compact, copy, archived);
                        await expectGeometry(compact, label);
                        await expectTextContrast(compact, label);
                    }
                    if (!archived) {
                        await expectHoverAffordance(page, compact, true, `compact action summary ${theme}/${locale}`);
                        const hostCard = compact.locator('xpath=ancestor::*[@data-slot="card"][1]');
                        await expectHoverAffordance(page, hostCard, false, `static section card ${theme}/${locale}`);
                    }
                    const quickViewAction = compact.getByRole('button', { name: RECORD.name, exact: true });
                    await expect(quickViewAction).toHaveAccessibleDescription(RECORD.code);
                    await tabTo(page, quickViewAction, `compact ${state}`);
                    await page.keyboard.press('Enter');
                    const quickView = page.getByRole('dialog');
                    await expect(quickView).toBeVisible();
                    await expect(quickView).toContainText(RECORD.name);
                    await page.keyboard.press('Escape');
                    await expect(quickView).toBeHidden();
                    await expect(quickViewAction).toBeFocused();

                    await page.setViewportSize(INITIAL_VIEWPORT);
                    await visit(page, `/kris/${fixture.kriId}`, presentation);
                    const expanded = summaryOf(page);
                    await expect(expanded).toHaveAttribute('data-related-record', 'expanded');
                    const expandedIdentity = await readIdentity(expanded);
                    // The same record: identical identity and lifecycle in both presentations.
                    expect(expandedIdentity.heading).toBe(compactIdentity.heading);
                    expect(expandedIdentity.identifier).toBe(compactIdentity.identifier);
                    expect(expandedIdentity.archived).toBe(compactIdentity.archived);
                    for (const viewport of VIEWPORTS) {
                        await page.setViewportSize(viewport);
                        await settle(page);
                        const label = `expanded ${state} ${theme}/${locale} @${viewport.width}`;
                        await expectContent(expanded, copy, true);
                        await expectStatus(expanded, copy, archived);
                        await expectGeometry(expanded, label);
                        await expectTextContrast(expanded, label);
                    }
                    const riskLink = expanded.getByRole('link', { name: new RegExp(`${RECORD.name}.*${copy.action}`) });
                    await expect(riskLink).toHaveAccessibleDescription(RECORD.code);
                    await expect(riskLink).toHaveAttribute('href', `/risks/${fixture.riskId}`);
                    await tabTo(page, riskLink, `expanded ${state}`);
                    await page.keyboard.press('Enter');
                    await expect(page).toHaveURL(new RegExp(`/risks/${fixture.riskId}$`));
                }
            });
        }
    }
});
