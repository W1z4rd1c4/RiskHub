import type { Page, TestInfo } from '@playwright/test';

import { expect, test } from './fixtures/auth.fixture';
import {
    E2E_ASSETS,
    E2E_PROCESSES,
    E2E_RISKS,
    E2E_THREATS,
    E2E_VENDORS,
} from './fixtures/e2e-data';
import {
    getApiBaseUrl,
    getControlByName,
    getDemoToken,
    getKRIByMetricName,
    getRiskByCode,
    getVendorByRegistration,
} from './helpers/api-auth';
import { expectPresentation, LOCALES, THEMES, withPresentation, type Presentation } from './helpers/presentation';
import { waitForDataLoad } from './helpers/wait';

/**
 * #182 cross-archetype closure matrix: every route family the router exposes (dashboard/report,
 * register, entity detail, editor, admin workbench) × the four supported desktop viewports ×
 * RiskHub/light/dark × English/Czech, measured from the rendered DOM of the real app shell.
 *
 * Per route and viewport:
 *  (a) no document-level horizontal overflow;
 *  (b) exactly one visible `h1`;
 *  (c) the main content region sits inside the app frame, right of the sidebar;
 *  (d) page-header controls and tabs are not clipped, unless their scroll container is an explicit
 *      keyboard-reachable overflow region (focusable, or a roving-focus tab list);
 *  (e) no two visible interactive controls of the page header or a tab list overlap;
 *  (f) heading / button / tab text is not clipped, unless it ends in an ellipsis and the full
 *      text stays available as a title or accessible name. A selected value truncated inside a
 *      select/combobox trigger is a form-field variant: it is listed in the summary, not failed.
 *
 * Each (archetype, theme, locale) is one test so the matrix spreads over the `ci` shards; within a
 * test every route loads once and is resized through the viewports (no reload per width). Run it
 * alone with `--grep @ui-matrix`. A compact JSON summary is attached to every test.
 */

const VIEWPORTS = [
    { width: 1024, height: 600 },
    { width: 1280, height: 720 },
    { width: 1440, height: 900 },
    { width: 1920, height: 1080 },
] as const;

const FIXTURE_NAMES = {
    control: 'E2E-CTRL-001 Motor UW Pricing Validation',
    issue: 'E2E-ISSUE-001 Motor pricing validation backlog',
    kri: 'E2E-KRI-004 Fraud Detection Rate',
    process: E2E_PROCESSES.CLAIMS_INTAKE.l1_process,
    asset: E2E_ASSETS.CORE_CLAIMS_SYSTEM.name,
    threat: E2E_THREATS.RANSOMWARE.name,
} as const;

type Ids = Record<'risk' | 'control' | 'kri' | 'issue' | 'vendor' | 'process' | 'asset' | 'threat' | 'department', number>;
type Role = 'cro' | 'admin';
interface ArchetypeCase {
    archetype: string;
    role: Role;
    routes: (ids: Ids) => string[];
}

const ARCHETYPES: ArchetypeCase[] = [
    {
        archetype: 'dashboard-report',
        role: 'cro',
        routes: () => [
            '/',
            '/?view=risk-committee',
            '/?view=ict-committee',
            '/ict-register/data-quality',
            '/evidence',
            '/vendor-reports',
        ],
    },
    {
        archetype: 'register',
        role: 'cro',
        routes: () => [
            '/risks',
            '/controls',
            '/kris',
            '/issues',
            '/vendors',
            '/processes',
            '/assets',
            '/threats',
            '/departments',
            '/approvals',
            '/notifications',
            '/activity-log',
            '/audit-trail',
            '/governance',
        ],
    },
    {
        archetype: 'entity-detail',
        role: 'cro',
        routes: (ids) => [
            `/risks/${ids.risk}`,
            `/controls/${ids.control}`,
            `/kris/${ids.kri}`,
            `/issues/${ids.issue}`,
            `/vendors/${ids.vendor}`,
            `/processes/${ids.process}`,
            `/assets/${ids.asset}`,
            `/threats/${ids.threat}`,
            `/departments/${ids.department}`,
        ],
    },
    {
        archetype: 'editor',
        role: 'cro',
        routes: (ids) => [
            '/risks/new',
            `/risks/${ids.risk}/edit`,
            '/controls/new',
            `/controls/${ids.control}/edit`,
            '/kris/new',
            '/issues/new',
            '/vendors/new',
            `/vendors/${ids.vendor}/edit`,
            '/processes/new',
            `/processes/${ids.process}/edit`,
            '/assets/new',
            `/assets/${ids.asset}/edit`,
            '/threats/new',
            `/threats/${ids.threat}/edit`,
        ],
    },
    {
        archetype: 'workbench',
        role: 'cro',
        routes: () => [
            '/risk-hub',
            '/risk-hub?tab=roles',
            '/risk-hub?tab=questionnaires',
            '/settings',
            '/settings?tab=appearance',
        ],
    },
    {
        archetype: 'admin-workbench',
        role: 'admin',
        routes: () => [
            '/admin',
            '/admin?tab=audit',
            '/admin?tab=sessions',
            '/admin/docs',
            '/users',
            '/users/new',
        ],
    },
];

interface ProbeResult {
    h1: number;
    controls: number;
    tabs: number;
    scrollRegions: number;
    namedTruncations: number;
    /** Selected values truncated inside a select/combobox trigger: recorded, not a violation. */
    fieldValueTruncations: string[];
    violations: string[];
}

interface RouteSummary {
    route: string;
    viewports: Record<string, Omit<ProbeResult, 'violations' | 'fieldValueTruncations'> & { violations: number; fieldValueTruncations: number }>;
}

async function lookupId(collection: string, search: string, field: string, token: string): Promise<number> {
    const response = await fetch(
        `${getApiBaseUrl()}/api/v1/${collection}?search=${encodeURIComponent(search)}&limit=100`,
        { headers: { Authorization: `Bearer ${token}` } },
    );
    expect(response.ok, `${collection} fixture lookup`).toBe(true);
    const body = await response.json() as { items?: Array<Record<string, unknown>> } | Array<Record<string, unknown>>;
    const items = Array.isArray(body) ? body : body.items ?? [];
    const match = items.find((item) => item[field] === search);
    expect(match, `${collection} fixture "${search}"`).toBeTruthy();
    return Number(match!.id);
}

async function resolveIds(): Promise<Ids> {
    const token = await getDemoToken({ email: 'cro@riskhub.local', fallbackUserIds: [2] });
    const [risk, control, kri, vendor] = await Promise.all([
        getRiskByCode(E2E_RISKS.PRIORITY_PRIVILEGED_APPROVAL.code),
        getControlByName(FIXTURE_NAMES.control),
        getKRIByMetricName(FIXTURE_NAMES.kri),
        getVendorByRegistration(E2E_VENDORS.ACTIVE_PRIMARY.registration_id),
    ]);
    const [issue, process, asset, threat] = await Promise.all([
        lookupId('issues', FIXTURE_NAMES.issue, 'title', token),
        lookupId('processes', FIXTURE_NAMES.process, 'l1_process', token),
        lookupId('assets', FIXTURE_NAMES.asset, 'name', token),
        lookupId('threats', FIXTURE_NAMES.threat, 'name', token),
    ]);
    const departments = await fetch(`${getApiBaseUrl()}/api/v1/departments`, { headers: { Authorization: `Bearer ${token}` } });
    expect(departments.ok, 'departments lookup').toBe(true);
    const departmentList = await departments.json() as Array<{ id: number }> | { items: Array<{ id: number }> };
    const department = (Array.isArray(departmentList) ? departmentList : departmentList.items)[0];
    for (const [name, record] of Object.entries({ risk, control, kri, vendor, department })) {
        expect(record?.id, `${name} fixture`).toBeTruthy();
    }
    return {
        risk: risk!.id, control: control!.id, kri: kri!.id, vendor: vendor!.id,
        issue, process, asset, threat, department: department.id,
    };
}

/** Resolves once layout signature and finite animations/transitions are stable for 3 frames. */
async function settle(page: Page): Promise<void> {
    await page.evaluate(() => {
        (window as unknown as { __uiMatrixStable: number }).__uiMatrixStable = 0;
    });
    await page.waitForFunction(() => {
        const state = window as unknown as { __uiMatrixSig?: string; __uiMatrixStable: number };
        const main = document.getElementById('main-content');
        const h1 = document.querySelector('h1');
        const rect = (element: Element | null | undefined) => {
            if (!element) return '-';
            const box = element.getBoundingClientRect();
            return `${Math.round(box.left)},${Math.round(box.width)},${Math.round(box.height)}`;
        };
        const signature = [
            document.documentElement.scrollWidth,
            document.documentElement.clientWidth,
            main?.scrollWidth,
            main?.scrollHeight,
            rect(main),
            rect(h1),
            rect(h1?.closest('header')),
            main?.getElementsByTagName('*').length,
        ].join('|');
        const animating = document.getAnimations().some((animation) => {
            const iterations = animation.effect?.getTiming().iterations;
            return animation.playState === 'running' && iterations !== Infinity;
        });
        if (animating || signature !== state.__uiMatrixSig) {
            state.__uiMatrixSig = signature;
            state.__uiMatrixStable = 0;
            return false;
        }
        state.__uiMatrixStable += 1;
        return state.__uiMatrixStable >= 3;
    }, undefined, { polling: 'raf', timeout: 20_000 });
}

/** In-page geometry probe; every number comes from the rendered layout, not from class strings. */
function probeLayout(): ProbeResult {
    const violations: string[] = [];
    const root = document.documentElement;
    const viewportWidth = root.clientWidth;
    const main = document.getElementById('main-content');
    const sidebar = [...document.querySelectorAll('aside')].find((element) => element.getBoundingClientRect().width > 1);

    const describe = (element: Element): string => {
        const role = element.getAttribute('role');
        const text = (element.getAttribute('aria-label') || element.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 40);
        const box = element.getBoundingClientRect();
        return `${element.tagName.toLowerCase()}${role ? `[role=${role}]` : ''} "${text}" @${Math.round(box.left)},${Math.round(box.top)} ${Math.round(box.width)}x${Math.round(box.height)}`;
    };
    const isVisible = (element: Element): boolean => {
        const box = element.getBoundingClientRect();
        if (box.width <= 1 || box.height <= 1) return false;
        if (!element.checkVisibility({ opacityProperty: true, visibilityProperty: true })) return false;
        return !element.closest('[aria-hidden="true"], [inert]');
    };
    const accessibleText = (element: Element): string => {
        const labelledBy = element.getAttribute('aria-labelledby');
        const labelled = labelledBy
            ? labelledBy.split(/\s+/).map((id) => document.getElementById(id)?.textContent ?? '').join(' ')
            : '';
        return [element.getAttribute('title'), element.getAttribute('aria-label'), labelled].filter(Boolean).join(' ').trim();
    };

    // (a) document-level horizontal overflow.
    if (root.scrollWidth > viewportWidth + 1) violations.push(`(a) document scrollWidth ${root.scrollWidth} > clientWidth ${viewportWidth}`);
    if (document.body.scrollWidth > viewportWidth + 1) violations.push(`(a) body scrollWidth ${document.body.scrollWidth} > clientWidth ${viewportWidth}`);

    // (b) exactly one visible h1.
    const headings = [...document.querySelectorAll('h1')].filter(isVisible);
    if (headings.length !== 1) violations.push(`(b) ${headings.length} visible h1: ${headings.map(describe).join('; ')}`);

    // (c) main content inside the app frame, not under the sidebar.
    if (!main) {
        violations.push('(c) no #main-content');
        return { h1: headings.length, controls: 0, tabs: 0, scrollRegions: 0, namedTruncations: 0, fieldValueTruncations: [], violations };
    }
    const mainBox = main.getBoundingClientRect();
    const sidebarRight = sidebar ? sidebar.getBoundingClientRect().right : 0;
    if (!sidebar) violations.push('(c) no visible sidebar');
    if (mainBox.left < sidebarRight - 1) violations.push(`(c) main left ${Math.round(mainBox.left)} under sidebar right ${Math.round(sidebarRight)}`);
    if (mainBox.right > viewportWidth + 1) violations.push(`(c) main right ${Math.round(mainBox.right)} > viewport ${viewportWidth}`);
    for (const heading of headings) {
        const box = heading.getBoundingClientRect();
        if (box.left < mainBox.left - 1 || box.right > mainBox.right + 1) violations.push(`(c) h1 outside main: ${describe(heading)}`);
    }

    // (d) + (e): page-header controls and tab lists.
    const interactive = 'button, a[href], input:not([type="hidden"]), select, textarea, [role="button"], [role="tab"], [role="combobox"], [role="switch"], [role="checkbox"], [role="radio"]';
    const header = headings[0]?.closest('header') ?? null;
    const headerControls = header ? [...header.querySelectorAll(interactive)].filter(isVisible) : [];
    const tabLists = [...main.querySelectorAll('[role="tablist"]')].filter(isVisible);
    const tabs = tabLists.flatMap((list) => [...list.querySelectorAll('[role="tab"]')]
        .filter((tab) => tab.checkVisibility({ opacityProperty: true, visibilityProperty: true })));
    let scrollRegions = 0;

    const checkContained = (control: Element) => {
        const box = control.getBoundingClientRect();
        for (let ancestor = control.parentElement; ancestor; ancestor = ancestor.parentElement) {
            const style = getComputedStyle(ancestor);
            const clipsX = style.overflowX !== 'visible';
            const clipsY = style.overflowY === 'hidden' || style.overflowY === 'clip';
            if (clipsX || clipsY) {
                const bounds = ancestor.getBoundingClientRect();
                const outsideX = clipsX && (box.left < bounds.left - 1 || box.right > bounds.right + 1);
                const outsideY = clipsY && (box.top < bounds.top - 1 || box.bottom > bounds.bottom + 1);
                if (outsideX || outsideY) {
                    const scrollable = style.overflowX === 'auto' || style.overflowX === 'scroll';
                    const keyboardReachable = ancestor.tabIndex >= 0 || (control.getAttribute('role') === 'tab' && ancestor.contains(control.closest('[role="tablist"]')));
                    if (scrollable && keyboardReachable && ancestor !== main) {
                        scrollRegions += 1;
                    } else {
                        violations.push(`(d) clipped by ${ancestor.tagName.toLowerCase()}${ancestor.id ? `#${ancestor.id}` : ''} (overflow ${style.overflowX}/${style.overflowY}): ${describe(control)}`);
                    }
                    return;
                }
            }
            if (ancestor === main) break;
        }
        if (box.left < -1 || box.right > viewportWidth + 1) violations.push(`(d) outside viewport: ${describe(control)}`);
    };
    headerControls.forEach(checkContained);
    tabs.forEach(checkContained);

    const overlapGroups = [headerControls, ...tabLists.map((list) => [...list.querySelectorAll(interactive)].filter(isVisible))];
    for (const group of overlapGroups) {
        group.forEach((first, index) => {
            const a = first.getBoundingClientRect();
            for (const second of group.slice(index + 1)) {
                if (first.contains(second) || second.contains(first)) continue;
                const b = second.getBoundingClientRect();
                const width = Math.min(a.right, b.right) - Math.max(a.left, b.left);
                const height = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
                if (width > 1 && height > 1) violations.push(`(e) overlap ${describe(first)} × ${describe(second)}`);
            }
        });
    }

    // (f) heading / button / tab text clipping. A select/combobox trigger is a form field, not an
    // action: its selected value may truncate (the full option stays in the listbox), so those are
    // recorded in the summary for review instead of failing the contract.
    let namedTruncations = 0;
    const fieldValueTruncations: string[] = [];
    const textOwners = [...main.querySelectorAll('h1, h2, h3, h4, h5, h6, button, [role="tab"], [role="button"]')].filter(isVisible);
    const checked = new Set<Element>();
    for (const owner of textOwners) {
        for (const element of [owner, ...owner.querySelectorAll('*')]) {
            if (checked.has(element)) continue;
            checked.add(element);
            const hasText = [...element.childNodes].some((node) => node.nodeType === Node.TEXT_NODE && node.textContent?.trim());
            if (!hasText || !isVisible(element)) continue;
            const style = getComputedStyle(element);
            if (style.display === 'inline' || style.display === 'contents') continue;
            const clippedX = element.scrollWidth > element.clientWidth + 1;
            const clippedY = (style.overflowY === 'hidden' || style.overflowY === 'clip') && element.scrollHeight > element.clientHeight + 1;
            if (!clippedX && !clippedY) continue;
            const ellipsis = style.textOverflow === 'ellipsis' || style.webkitLineClamp !== 'none';
            const fullText = (element.textContent ?? '').trim();
            const named = [element, element.closest('button, a, [role="tab"], [role="button"], h1, h2, h3, h4, h5, h6, [title]')]
                .filter((candidate): candidate is Element => candidate !== null)
                .some((candidate) => accessibleText(candidate).includes(fullText.slice(0, 20)));
            if (ellipsis && named) {
                namedTruncations += 1;
            } else if (ellipsis && element.closest('[role="combobox"]')) {
                fieldValueTruncations.push(describe(element));
            } else {
                violations.push(`(f) clipped text (scroll ${element.scrollWidth}x${element.scrollHeight} > client ${element.clientWidth}x${element.clientHeight}, ellipsis=${ellipsis}, named=${named}): ${describe(element)}`);
            }
        }
    }

    return {
        h1: headings.length, controls: headerControls.length, tabs: tabs.length, scrollRegions, namedTruncations,
        fieldValueTruncations, violations,
    };
}

async function loadRoute(page: Page, route: string, presentation: Presentation, first: boolean): Promise<string[]> {
    const issues: string[] = [];
    await page.goto(route);
    await page.waitForLoadState('networkidle');
    await waitForDataLoad(page, 30_000);
    if (first) await expectPresentation(page, presentation);
    await expect(page.locator('#main-content'), `${route}: app shell`).toBeVisible();
    await expect(page.locator('#main-content h1').first(), `${route}: page title`).toBeVisible({ timeout: 20_000 });
    const expected = new URL(route, 'http://matrix.local');
    const actual = new URL(page.url());
    if (actual.pathname !== expected.pathname) issues.push(`route redirected to ${actual.pathname}${actual.search}`);
    return issues;
}

async function runArchetype(page: Page, testInfo: TestInfo, archetype: ArchetypeCase, presentation: Presentation): Promise<void> {
    await withPresentation(page, presentation);
    const ids = await resolveIds();
    const failures: string[] = [];
    const summary: RouteSummary[] = [];
    const fieldValueTruncations = new Set<string>();

    for (const [index, route] of archetype.routes(ids).entries()) {
        await page.setViewportSize(VIEWPORTS[0]);
        const routeIssues = await loadRoute(page, route, presentation, index === 0);
        failures.push(...routeIssues.map((issue) => `${route}: ${issue}`));
        const routeSummary: RouteSummary = { route, viewports: {} };
        for (const viewport of VIEWPORTS) {
            const label = `${viewport.width}x${viewport.height}`;
            await page.setViewportSize(viewport);
            await settle(page);
            const result = await page.evaluate(probeLayout);
            routeSummary.viewports[label] = {
                ...result, violations: result.violations.length, fieldValueTruncations: result.fieldValueTruncations.length,
            };
            result.fieldValueTruncations.forEach((field) => fieldValueTruncations.add(`${route} ${label}: ${field}`));
            failures.push(...result.violations.map((violation) => `${route} ${label}: ${violation}`));
        }
        summary.push(routeSummary);
    }

    await testInfo.attach('ui-consistency-matrix.json', {
        contentType: 'application/json',
        body: JSON.stringify({
            archetype: archetype.archetype, ...presentation, failures,
            fieldValueTruncations: [...fieldValueTruncations], routes: summary,
        }),
    });
    expect(failures, `${archetype.archetype} ${presentation.theme} ${presentation.locale}: layout violations`).toEqual([]);
}

test.describe('UI consistency matrix (#182)', { tag: '@ui-matrix' }, () => {
    test.describe.configure({ mode: 'parallel' });

    for (const archetype of ARCHETYPES) {
        for (const theme of THEMES) {
            for (const locale of LOCALES) {
                const title = `${archetype.archetype} routes hold the layout contract: ${theme} ${locale}`;
                if (archetype.role === 'admin') {
                    test(title, async ({ adminPage: page }, testInfo) => {
                        test.setTimeout(240_000);
                        await runArchetype(page, testInfo, archetype, { theme, locale });
                    });
                } else {
                    test(title, async ({ croPage: page }, testInfo) => {
                        test.setTimeout(240_000);
                        await runArchetype(page, testInfo, archetype, { theme, locale });
                    });
                }
            }
        }
    }
});
