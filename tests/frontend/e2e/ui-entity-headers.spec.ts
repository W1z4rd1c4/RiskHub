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
import { expectPresentation, LOCALES, THEMES, withPresentation, type Locale, type Presentation } from './helpers/presentation';
import { waitForDataLoad } from './helpers/wait';

/**
 * #185 cross-page rendered comparison of the entity detail headers and section typography.
 *
 * The eight business detail families (Risk, Control, KRI, Issue, Process, Asset, Vendor, Threat) and
 * the Admin workbench header load with long intercepted titles, identifiers, metadata and
 * descriptions, at the #182 viewports (1024×600, 1280×720, 1440×900, 1920×1080) × RiskHub/light/dark
 * × English/Czech, as the CRO and as the risk manager (each role's own capability-allowed header
 * actions; the administrator has no business-register access and is measured on the Admin
 * workbench). Measured from the rendered DOM (computed styles and layout boxes), per page and
 * viewport:
 *  (a) exactly one visible `h1`, the first heading of the main region, and no heading level is
 *      skipped on the way down (heading order follows the outline);
 *  (b) every title role computes one type recipe across all pages: page title `h1`, section title
 *      `h2`, card / subsection title `h3`, and the entity identifier;
 *  (c) the identifier is its own element with the seeded code, outside the `h1`, followed by a
 *      named separator, and never overlaps the title; families without a business identifier
 *      render none (never a database id);
 *  (d) header slots (identifier, title, statuses, metadata, description, supplementary, actions)
 *      stay inside the header and the main region, do not overlap, and do not clip their text;
 *  (e) every header action is visible, unclipped, uncovered and focusable at every width, and the
 *      same actions render at every width (none hidden to make the header fit).
 */

/** #182 desktop viewports: the 1024px floor at a short height, then the common desktop sizes. */
const VIEWPORTS = [
    { width: 1024, height: 600 },
    { width: 1280, height: 720 },
    { width: 1440, height: 900 },
    { width: 1920, height: 1080 },
] as const;

const LONG_COPY: Record<Locale, { title: string; metadata: string; description: string }> = {
    en: {
        title: 'Extraordinarily long cross-border reinsurance counterparty concentration and recoverables monitoring record '
            + 'Counterpartyconcentrationrecoverablesmonitoringworkstream',
        metadata: 'Reinsurance counterparty management and recoverables oversight across regional entities',
        description: 'A deliberately long description that keeps wrapping inside the header column. '.repeat(4).trim(),
    },
    cs: {
        title: 'Mimořádně dlouhý název záznamu o koncentraci pohledávek vůči zajišťovacím protistranám a sledování návratnosti '
            + 'Nejnepravděpodobnějšímizajišťovacímiprotistranami',
        metadata: 'Řízení zajišťovacích protistran a dohled nad návratností pohledávek napříč regionálními entitami',
        description: 'Záměrně dlouhý popis, který se musí zalamovat uvnitř sloupce záhlaví a nesmí přetékat. '.repeat(4).trim(),
    },
};

const ADMIN_ROUTES = ['/admin', '/admin?tab=logs', '/admin?tab=audit', '/admin?tab=sessions'] as const;

const LONG_IDENTIFIER = 'E2E-HDR-185-LONG-BUSINESS-IDENTIFIER-SEGMENT-FOR-WRAPPING';

type Family = 'risk' | 'control' | 'kri' | 'issue' | 'process' | 'asset' | 'vendor' | 'threat';
type Ids = Record<Family, number>;

interface FamilyCase {
    family: Family;
    collection: string;
    route: (id: number) => string;
    titleField: string;
    /** The business identifier field; absent for families that have none. */
    identifierField?: string;
    /** Extra text fields that feed the header metadata / description slots. */
    metadataFields: string[];
    descriptionField?: string;
}

const FAMILIES: FamilyCase[] = [
    { family: 'risk', collection: 'risks', route: (id) => `/risks/${id}`, titleField: 'name', identifierField: 'risk_id_code', metadataFields: ['process'], descriptionField: 'description' },
    { family: 'control', collection: 'controls', route: (id) => `/controls/${id}`, titleField: 'name', metadataFields: [], descriptionField: 'description' },
    { family: 'kri', collection: 'kris', route: (id) => `/kris/${id}`, titleField: 'metric_name', metadataFields: [], descriptionField: 'description' },
    { family: 'issue', collection: 'issues', route: (id) => `/issues/${id}`, titleField: 'title', metadataFields: [], descriptionField: 'description' },
    { family: 'process', collection: 'processes', route: (id) => `/processes/${id}`, titleField: 'l1_process', identifierField: 'f_code', metadataFields: ['l0_area', 'l2_subprocess'] },
    { family: 'asset', collection: 'assets', route: (id) => `/assets/${id}`, titleField: 'name', metadataFields: [], descriptionField: 'description' },
    { family: 'vendor', collection: 'vendors', route: (id) => `/vendors/${id}`, titleField: 'name', identifierField: 'registration_id', metadataFields: ['process', 'subprocess'], descriptionField: 'description' },
    { family: 'threat', collection: 'threats', route: (id) => `/threats/${id}`, titleField: 'name', metadataFields: [], descriptionField: 'relevant_subject' },
];

const FIXTURE_NAMES = {
    control: 'E2E-CTRL-001 Motor UW Pricing Validation',
    issue: 'E2E-ISSUE-001 Motor pricing validation backlog',
    kri: 'E2E-KRI-004 Fraud Detection Rate',
    process: E2E_PROCESSES.CLAIMS_INTAKE.l1_process,
    asset: E2E_ASSETS.CORE_CLAIMS_SYSTEM.name,
    threat: E2E_THREATS.RANSOMWARE.name,
} as const;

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
    for (const [name, record] of Object.entries({ risk, control, kri, vendor })) {
        expect(record?.id, `${name} fixture`).toBeTruthy();
    }
    return { risk: risk!.id, control: control!.id, kri: kri!.id, vendor: vendor!.id, issue, process, asset, threat };
}

/** Serves the real detail record with long title / identifier / metadata / description text. */
async function interceptLongRecord(page: Page, family: FamilyCase, id: number, locale: Locale): Promise<void> {
    const copy = LONG_COPY[locale];
    await page.route((url) => url.pathname === `/api/v1/${family.collection}/${id}`, async (route, request) => {
        if (request.method() !== 'GET') {
            await route.continue();
            return;
        }
        const response = await route.fetch();
        const record = await response.json() as Record<string, unknown>;
        record[family.titleField] = copy.title;
        if (family.identifierField) record[family.identifierField] = LONG_IDENTIFIER;
        for (const field of family.metadataFields) record[field] = copy.metadata;
        if (family.descriptionField) record[family.descriptionField] = copy.description;
        await route.fulfill({ response, json: record });
    });
}

/** Waits for web fonts and for finite animations / layout to settle. */
async function settle(page: Page): Promise<void> {
    await page.evaluate(async () => {
        await document.fonts.ready;
    });
    await page.waitForFunction(() => {
        const state = window as unknown as { __hdrSig?: string; __hdrStable?: number };
        const header = document.querySelector('#main-content header');
        const box = header?.getBoundingClientRect();
        const signature = `${box?.width}|${box?.height}|${document.getElementById('main-content')?.scrollHeight}`;
        const animating = document.getAnimations().some((animation) => animation.playState === 'running'
            && animation.effect?.getTiming().iterations !== Infinity);
        if (animating || signature !== state.__hdrSig) {
            state.__hdrSig = signature;
            state.__hdrStable = 0;
            return false;
        }
        state.__hdrStable = (state.__hdrStable ?? 0) + 1;
        return state.__hdrStable >= 3;
    }, undefined, { polling: 'raf', timeout: 20_000 });
}

interface TypeRecipe {
    fontFamily: string;
    fontSize: string;
    fontWeight: string;
    lineHeight: string;
    letterSpacing: string;
    textTransform: string;
    color: string;
}

interface HeaderProbe {
    h1Count: number;
    headings: string[];
    roles: { h1: TypeRecipe | null; h2: Array<{ text: string; recipe: TypeRecipe }>; h3: Array<{ text: string; recipe: TypeRecipe }> };
    identifier: { text: string; recipe: TypeRecipe; separatorName: string | null } | null;
    h1Text: string;
    actions: string[];
    violations: string[];
}

/** In-page probe: every value comes from computed styles and layout boxes. */
function probeHeader(expected: { title: string; identifier: string | null }): HeaderProbe {
    const violations: string[] = [];
    const main = document.getElementById('main-content');
    if (!main) {
        return { h1Count: 0, headings: [], roles: { h1: null, h2: [], h3: [] }, identifier: null, h1Text: '', actions: [], violations: ['no #main-content'] };
    }
    const viewportWidth = document.documentElement.clientWidth;
    const isVisible = (element: Element): boolean => {
        const box = element.getBoundingClientRect();
        if (box.width <= 1 || box.height <= 1) return false;
        if (!element.checkVisibility({ opacityProperty: true, visibilityProperty: true })) return false;
        return !element.closest('[aria-hidden="true"], [inert], [role="dialog"]');
    };
    const recipe = (element: Element): TypeRecipe => {
        const style = getComputedStyle(element);
        return {
            fontFamily: style.fontFamily,
            fontSize: style.fontSize,
            fontWeight: style.fontWeight,
            lineHeight: style.lineHeight,
            letterSpacing: style.letterSpacing,
            textTransform: style.textTransform,
            color: style.color,
        };
    };
    const text = (element: Element) => (element.textContent ?? '').replace(/\s+/g, ' ').trim();
    const describe = (element: Element) => {
        const box = element.getBoundingClientRect();
        return `${element.tagName.toLowerCase()}${element.getAttribute('data-slot') ? `[${element.getAttribute('data-slot')}]` : ''} "${text(element).slice(0, 32)}" @${Math.round(box.left)},${Math.round(box.top)} ${Math.round(box.width)}x${Math.round(box.height)}`;
    };
    const overlap = (a: DOMRect, b: DOMRect) => Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1
        && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1;
    const inside = (inner: DOMRect, outer: DOMRect) => inner.left >= outer.left - 1 && inner.right <= outer.right + 1
        && inner.top >= outer.top - 1 && inner.bottom <= outer.bottom + 1;

    // (a) one h1 and heading order.
    const headingElements = [...main.querySelectorAll('h1, h2, h3, h4, h5, h6')].filter(isVisible);
    const h1s = headingElements.filter((heading) => heading.tagName === 'H1');
    if (h1s.length !== 1) violations.push(`(a) ${h1s.length} visible h1`);
    if (headingElements[0] && headingElements[0].tagName !== 'H1') violations.push(`(a) first heading is ${describe(headingElements[0])}`);
    let previous = 0;
    for (const heading of headingElements) {
        const level = Number(heading.tagName.slice(1));
        if (previous > 0 && level > previous + 1) violations.push(`(a) heading level skipped h${previous} -> ${describe(heading)}`);
        previous = level;
    }

    const h1 = h1s[0] ?? null;
    const header = h1?.closest('header') ?? null;
    if (!h1 || !header) {
        return {
            h1Count: h1s.length, headings: headingElements.map((heading) => heading.tagName.toLowerCase()),
            roles: { h1: null, h2: [], h3: [] }, identifier: null, h1Text: '', actions: [], violations: [...violations, '(d) no header around the h1'],
        };
    }
    if (text(h1) !== expected.title) violations.push(`(c) h1 text "${text(h1).slice(0, 40)}" is not the record title`);

    // (c) identifier separation.
    const identifierElement = header.querySelector('[data-slot="entity-identifier"]');
    let identifier: HeaderProbe['identifier'] = null;
    if (expected.identifier === null) {
        if (identifierElement) violations.push(`(c) unexpected identifier ${describe(identifierElement)}`);
        if (header.querySelector('[role="separator"]')) violations.push('(c) separator without an identifier');
    } else if (!identifierElement) {
        violations.push('(c) identifier missing');
    } else {
        if (text(identifierElement) !== expected.identifier) violations.push(`(c) identifier text "${text(identifierElement)}"`);
        if (h1.contains(identifierElement) || identifierElement.contains(h1)) violations.push('(c) identifier nested with the h1');
        if (text(h1).includes(expected.identifier)) violations.push('(c) identifier concatenated into the h1');
        const separator = identifierElement.nextElementSibling;
        const separatorName = separator?.getAttribute('role') === 'separator' ? separator.getAttribute('aria-label') : null;
        if (!separatorName) violations.push('(c) identifier is not followed by a named separator');
        if (overlap(identifierElement.getBoundingClientRect(), h1.getBoundingClientRect())) violations.push('(c) identifier overlaps the h1');
        if (separator && overlap(separator.getBoundingClientRect(), h1.getBoundingClientRect())) violations.push('(c) separator overlaps the h1');
        identifier = { text: text(identifierElement), recipe: recipe(identifierElement), separatorName };
    }

    // (d) containment, overlap and clipping of the header slots.
    const mainBox = main.getBoundingClientRect();
    const headerBox = header.getBoundingClientRect();
    if (headerBox.left < mainBox.left - 1 || headerBox.right > mainBox.right + 1) violations.push(`(d) header outside main: ${describe(header)}`);
    const slotSelectors = ['[data-slot="entity-identifier"]', 'h1', '[data-slot="entity-statuses"]', '[data-slot="entity-metadata"]',
        '[data-slot="entity-description"]', '[data-slot="entity-supplementary"]', '[data-slot="entity-actions"]'];
    const slots = slotSelectors.map((selector) => header.querySelector(selector)).filter((slot): slot is Element => slot !== null && isVisible(slot));
    for (const slot of slots) {
        const box = slot.getBoundingClientRect();
        if (!inside(box, headerBox)) violations.push(`(d) slot outside header: ${describe(slot)}`);
        if (box.right > viewportWidth + 1) violations.push(`(d) slot outside viewport: ${describe(slot)}`);
        if (slot.scrollWidth > slot.clientWidth + 1) violations.push(`(d) slot text clipped (${slot.scrollWidth} > ${slot.clientWidth}): ${describe(slot)}`);
        for (const child of [...slot.children].filter(isVisible)) {
            if (!inside(child.getBoundingClientRect(), box)) violations.push(`(d) item outside its slot: ${describe(child)}`);
        }
    }
    slots.forEach((first, index) => {
        for (const second of slots.slice(index + 1)) {
            if (first.contains(second) || second.contains(first)) continue;
            if (overlap(first.getBoundingClientRect(), second.getBoundingClientRect())) violations.push(`(d) overlap ${describe(first)} × ${describe(second)}`);
        }
    });
    for (const group of slots.filter((slot) => slot.matches('[data-slot="entity-statuses"], [data-slot="entity-metadata"], [data-slot="entity-supplementary"], [data-slot="entity-actions"]'))) {
        const items = [...group.children].filter(isVisible);
        items.forEach((first, index) => {
            for (const second of items.slice(index + 1)) {
                if (overlap(first.getBoundingClientRect(), second.getBoundingClientRect())) violations.push(`(d) overlap ${describe(first)} × ${describe(second)}`);
            }
        });
    }

    // (e) every header action is visible, unclipped, uncovered and focusable.
    const actionSlot = header.querySelector('[data-slot="entity-actions"]');
    const actionElements = actionSlot ? [...actionSlot.querySelectorAll('button, a[href]')].filter(isVisible) : [];
    const actions: string[] = [];
    for (const action of actionElements) {
        const name = (action.getAttribute('aria-label') || text(action)).slice(0, 60);
        actions.push(name);
        const box = action.getBoundingClientRect();
        if (box.left < mainBox.left - 1 || box.right > Math.min(mainBox.right, viewportWidth) + 1) violations.push(`(e) action outside main: ${describe(action)}`);
        if (action.scrollWidth > action.clientWidth + 1) violations.push(`(e) action label clipped: ${describe(action)}`);
        action.scrollIntoView({ block: 'center', inline: 'nearest' });
        const centre = action.getBoundingClientRect();
        const hit = document.elementFromPoint(centre.left + centre.width / 2, centre.top + centre.height / 2);
        if (!hit || !(action === hit || action.contains(hit))) violations.push(`(e) action covered by ${hit ? describe(hit) : 'nothing'}: ${describe(action)}`);
        (action as HTMLElement).focus();
        if (document.activeElement !== action) violations.push(`(e) action not focusable: ${describe(action)}`);
        (action as HTMLElement).blur();
    }
    window.scrollTo(0, 0);
    main.scrollTo?.(0, 0);

    const sectionTitles = (tag: 'H2' | 'H3') => headingElements.filter((heading) => heading.tagName === tag)
        .map((heading) => ({ text: text(heading).slice(0, 40), recipe: recipe(heading) }));
    return {
        h1Count: h1s.length,
        headings: headingElements.map((heading) => heading.tagName.toLowerCase()),
        roles: { h1: recipe(h1), h2: sectionTitles('H2'), h3: sectionTitles('H3') },
        identifier,
        h1Text: text(h1),
        actions,
        violations,
    };
}

/** Typography that must be identical for one role; colour is compared within a theme only. */
const recipeKey = (recipe: TypeRecipe) => JSON.stringify(recipe);

interface PageResult {
    page: string;
    viewport: string;
    probe: HeaderProbe;
}

function compareRoles(results: PageResult[], failures: string[]): void {
    for (const viewport of new Set(results.map((result) => result.viewport))) {
        const atWidth = results.filter((result) => result.viewport === viewport);
        const roleSamples: Record<string, Array<{ where: string; key: string }>> = { h1: [], h2: [], h3: [], identifier: [] };
        for (const { page, probe } of atWidth) {
            if (probe.roles.h1) roleSamples.h1.push({ where: page, key: recipeKey(probe.roles.h1) });
            probe.roles.h2.forEach((title) => roleSamples.h2.push({ where: `${page} "${title.text}"`, key: recipeKey(title.recipe) }));
            probe.roles.h3.forEach((title) => roleSamples.h3.push({ where: `${page} "${title.text}"`, key: recipeKey(title.recipe) }));
            if (probe.identifier) roleSamples.identifier.push({ where: page, key: recipeKey(probe.identifier.recipe) });
        }
        for (const [role, samples] of Object.entries(roleSamples)) {
            const recipes = new Map<string, string[]>();
            samples.forEach(({ where, key }) => recipes.set(key, [...(recipes.get(key) ?? []), where]));
            if (recipes.size > 1) {
                failures.push(`${viewport} (b) ${role} has ${recipes.size} recipes: ${[...recipes.entries()]
                    .map(([key, where]) => `${key} ← ${where.slice(0, 4).join(', ')}${where.length > 4 ? ` +${where.length - 4}` : ''}`).join(' | ')}`);
            }
        }
    }
    // (e) no action is hidden at any width.
    for (const page of new Set(results.map((result) => result.page))) {
        const sets = results.filter((result) => result.page === page).map((result) => result.probe.actions.join(' | '));
        if (new Set(sets).size > 1) failures.push(`${page} (e) the header actions differ by width: ${[...new Set(sets)].join(' ≠ ')}`);
    }
}

async function measure(page: Page, label: string, expected: { title: string; identifier: string | null }, results: PageResult[], failures: string[]): Promise<void> {
    for (const viewport of VIEWPORTS) {
        const size = `${viewport.width}x${viewport.height}`;
        await page.setViewportSize(viewport);
        await settle(page);
        const probe = await page.evaluate(probeHeader, expected);
        results.push({ page: label, viewport: size, probe });
        failures.push(...probe.violations.map((violation) => `${label} ${size}: ${violation}`));
    }
}

async function openPage(page: Page, route: string): Promise<void> {
    await page.goto(route);
    await page.waitForLoadState('networkidle');
    await waitForDataLoad(page, 30_000);
    await expect(page.locator('#main-content h1').first(), `${route}: page title`).toBeVisible({ timeout: 20_000 });
}

async function runComparison(
    croPage: Page,
    riskManagerPage: Page,
    adminPage: Page,
    testInfo: TestInfo,
    presentation: Presentation,
): Promise<void> {
    await withPresentation(croPage, presentation);
    await withPresentation(riskManagerPage, presentation);
    await withPresentation(adminPage, presentation);
    const ids = await resolveIds();
    const copy = LONG_COPY[presentation.locale];
    const results: PageResult[] = [];
    const failures: string[] = [];

    // C3-P1: each business role renders its own capability-allowed header actions; all must fit at
    // every width.
    for (const [role, page] of [['cro', croPage], ['risk-manager', riskManagerPage]] as const) {
        for (const [index, family] of FAMILIES.entries()) {
            await interceptLongRecord(page, family, ids[family.family], presentation.locale);
            await page.setViewportSize(VIEWPORTS[0]);
            await openPage(page, family.route(ids[family.family]));
            if (index === 0) await expectPresentation(page, presentation);
            await expect(page.locator('#main-content h1')).toHaveText(copy.title);
            await measure(page, `${role} ${family.family}`, { title: copy.title, identifier: family.identifierField ? LONG_IDENTIFIER : null }, results, failures);
        }
    }

    // The Admin workbench renders the standard PageHeader and its panels use the same title roles
    // (no compact title variant).
    for (const [index, route] of ADMIN_ROUTES.entries()) {
        await adminPage.setViewportSize(VIEWPORTS[0]);
        await openPage(adminPage, route);
        if (index === 0) await expectPresentation(adminPage, presentation);
        const adminTitle = (await adminPage.locator('#main-content h1').innerText()).trim();
        await measure(adminPage, `admin ${route}`, { title: adminTitle, identifier: null }, results, failures);
    }

    compareRoles(results, failures);
    await testInfo.attach('ui-entity-headers.json', {
        contentType: 'application/json',
        body: JSON.stringify({
            ...presentation,
            failures,
            pages: results.map(({ page, viewport, probe }) => ({
                page, viewport, headings: probe.headings.join(' '), actions: probe.actions,
                identifier: probe.identifier?.text ?? null, h1: probe.roles.h1,
            })),
        }, null, 1),
    });
    expect(failures, `${presentation.theme} ${presentation.locale}: entity header contract`).toEqual([]);
}

test.describe('Entity headers and section typography (#185)', { tag: '@ui-entity-headers' }, () => {
    test.describe.configure({ mode: 'parallel' });

    for (const theme of THEMES) {
        for (const locale of LOCALES) {
            test(`eight detail families and the Admin header share one header contract: ${theme} ${locale}`, async ({ croPage, riskManagerPage, adminPage }, testInfo) => {
                test.setTimeout(540_000);
                await runComparison(croPage, riskManagerPage, adminPage, testInfo, { theme, locale });
            });
        }
    }
});
