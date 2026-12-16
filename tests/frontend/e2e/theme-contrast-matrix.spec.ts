import { jsonObject } from './helpers/jsonObject';
import fs from 'node:fs';
import path from 'node:path';

import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Locator, type Page, type TestInfo } from '@playwright/test';

import { getApiBaseUrl, getControlByName, getDemoTokenByAccountName, getVendorByRegistration } from './helpers/api-auth';
import { DEMO_ACCOUNTS, loginAsDemoUser, logout } from './helpers/login';
import { E2E_CONTROLS, E2E_VENDORS } from './fixtures/e2e-data';
import { normalizeComputedColor, readComputedColor } from './helpers/computedColor';
import { compareIncompleteCounts } from './helpers/incompleteContrastBaseline';
import { measureRenderedContrast, renderedContrast } from './helpers/renderedContrast';
import { waitForDataLoad } from './helpers/wait';

type AuditTheme = 'riskhub' | 'light' | 'dark';

const THEMES: AuditTheme[] = ['riskhub', 'light', 'dark'];
const VIEWPORTS = [
  { width: 1024, height: 900 },
  { width: 1440, height: 900 },
] as const;

const STATIC_AUDIT_ROUTES = [
  '/',
  '/issues',
  '/kris',
  '/departments',
  '/approvals',
  '/activity-log',
  '/vendor-reports',
  '/governance',
] as const;
const ADMIN_AUDIT_ROUTE = '/users';

const DETAIL_FAMILIES = [
  { apiPath: '/api/v1/controls?skip=0&limit=1', routePrefix: '/controls' },
  { apiPath: '/api/v1/risks?skip=0&limit=1', routePrefix: '/risks' },
  { apiPath: '/api/v1/issues?skip=0&limit=1', routePrefix: '/issues' },
  { apiPath: '/api/v1/kris?page=1&size=1', routePrefix: '/kris' },
  { apiPath: '/api/v1/departments', routePrefix: '/departments' },
  { apiPath: '/api/v1/vendors?skip=0&limit=1', routePrefix: '/vendors' },
  { apiPath: '/api/v1/processes?skip=0&limit=1', routePrefix: '/processes' },
  { apiPath: '/api/v1/assets?skip=0&limit=1', routePrefix: '/assets' },
  { apiPath: '/api/v1/threats?skip=0&limit=1', routePrefix: '/threats' },
] as const;

interface IdentifiedRecord {
  id?: string | number;
}

async function resolveThemeColor(
  page: Page,
  property: 'backgroundColor' | 'color',
  value: string,
): Promise<string> {
  return page.evaluate(({ propertyName, propertyValue }) => {
    const probe = document.createElement('span');
    probe.style[propertyName] = propertyValue;
    document.body.append(probe);
    const color = getComputedStyle(probe)[propertyName];
    probe.remove();
    return color;
  }, { propertyName: property, propertyValue: value });
}

async function seedTheme(page: Page, theme: AuditTheme): Promise<void> {
  await page.addInitScript(({ themeValue }) => {
    localStorage.setItem('riskhub-theme', themeValue);
    localStorage.setItem('riskhub-language', 'en');
  }, { themeValue: theme });

  await page.route('**/api/v1/preferences', async (route, request) => {
    if (request.method() !== 'GET') {
      await route.continue();
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ theme, language: 'en' }),
    });
  });
}

function firstRecord(payload: unknown): IdentifiedRecord | null {
  if (Array.isArray(payload)) {
    return (payload[0] as IdentifiedRecord | undefined) ?? null;
  }
  if (!payload || typeof payload !== 'object') {
    return null;
  }
  const items = (payload as { items?: unknown }).items;
  if (!Array.isArray(items)) {
    return null;
  }
  return (items[0] as IdentifiedRecord | undefined) ?? null;
}

async function resolveAuditRoutes(page: Page): Promise<string[]> {
  const token = await getDemoTokenByAccountName(DEMO_ACCOUNTS.CRO);
  const routes: string[] = [...STATIC_AUDIT_ROUTES];

  for (const family of DETAIL_FAMILIES) {
    const response = await page.request.get(new URL(family.apiPath, getApiBaseUrl()).toString(), {
      headers: { Authorization: `Bearer ${token}` },
    });
    expect(response.ok(), `fixture lookup ${family.apiPath}`).toBe(true);
    const record = firstRecord(await response.json());
    expect(record?.id, `runtime fixture ${family.routePrefix}`).toBeTruthy();
    routes.push(`${family.routePrefix}/${String(record?.id)}`);
  }

  return routes;
}

type AxeResults = Awaited<ReturnType<AxeBuilder['analyze']>>;

// Ratchet for unresolved axe `incomplete` colour-contrast nodes (NEW-V1-02):
// per theme@viewport and route (detail ids normalised to `:id`), the count may
// only go down, and a decrease fails until it is recorded
// (`compareIncompleteCounts`). Rewrite after an intended improvement with
// `UPDATE_CONTRAST_BASELINE=1 … theme-contrast-matrix.spec.ts --workers=1`; `=1` refuses to
// raise a recorded count, `UPDATE_CONTRAST_BASELINE=force` is for a reviewed increase only.
const INCOMPLETE_BASELINE_PATH = path.resolve(__dirname, 'theme-contrast-incomplete-baseline.json');
const UPDATE_CONTRAST_BASELINE = ['1', 'force'].includes(process.env.UPDATE_CONTRAST_BASELINE ?? '');
const FORCE_CONTRAST_BASELINE = process.env.UPDATE_CONTRAST_BASELINE === 'force';

interface IncompleteBaseline {
  description: string;
  matrix: Record<string, Record<string, number>>;
}

function routeKey(route: string): string {
  return route.replace(/\/\d+(?=\/|$)/g, '/:id');
}

function readIncompleteBaseline(): IncompleteBaseline | null {
  if (!fs.existsSync(INCOMPLETE_BASELINE_PATH)) return null;
  return JSON.parse(fs.readFileSync(INCOMPLETE_BASELINE_PATH, 'utf8')) as IncompleteBaseline;
}

function writeIncompleteBaseline(matrixKey: string, counts: Record<string, number>): void {
  const matrix = { ...(readIncompleteBaseline()?.matrix ?? {}), [matrixKey]: counts };
  const sorted = Object.fromEntries(Object.keys(matrix).sort().map((key) => [
    key,
    Object.fromEntries(Object.entries(matrix[key]).sort(([left], [right]) => left.localeCompare(right))),
  ]));
  const baseline: IncompleteBaseline = {
    description: 'Unresolved axe incomplete color-contrast nodes per theme@viewport and route (measured below AA, '
      + 'or not measurable over a gradient); may only go down. See theme-contrast-matrix.spec.ts and '
      + 'docs/audits/2026-09-30-frontend-ui-consistency-audit.md NEW-V1-02.',
    matrix: sorted,
  };
  fs.writeFileSync(INCOMPLETE_BASELINE_PATH, `${JSON.stringify(baseline, null, 2)}\n`);
}

interface IncompleteContrastFinding {
  target: string;
  html: string;
  reason: string;
  ratio: number | null;
  required: number;
}

/**
 * NEW-V1-02: axe classifies text it cannot resolve (text over `backdrop-blur`
 * glass, overlapping layers, pseudo content) as `incomplete`, which this matrix
 * used to ignore while white-on-white text shipped. Every incomplete
 * `color-contrast` node is measured with the rendered-contrast compositing
 * kernel; a node below its AA requirement (4.5:1, 3:1 for large text) or one
 * that cannot be measured (gradient background) stays unresolved and is
 * ratcheted against `theme-contrast-incomplete-baseline.json`.
 */
async function measuredIncompleteContrast(page: Page, result: AxeResults): Promise<IncompleteContrastFinding[]> {
  const findings: IncompleteContrastFinding[] = [];
  for (const rule of result.incomplete.filter((candidate) => candidate.id === 'color-contrast')) {
    for (const node of rule.nodes) {
      const reason = node.any
        .map((check) => (check.data as { messageKey?: string } | null)?.messageKey ?? check.message)
        .join('; ');
      const selector = node.target.at(-1);
      const finding = { target: JSON.stringify(node.target), html: node.html.slice(0, 160), reason };
      if (node.target.length !== 1 || typeof selector !== 'string') {
        findings.push({ ...finding, ratio: null, required: 4.5 });
        continue;
      }
      const element = page.locator(selector).first();
      // Bounded: a node that left the DOM after the axe pass must not stall the matrix
      // until the test timeout; it is recorded as unresolved instead.
      const measured = await element.evaluate((node) => {
        const style = getComputedStyle(node);
        const fontSize = Number.parseFloat(style.fontSize);
        const large = fontSize >= 24 || (fontSize >= 18.66 && Number.parseInt(style.fontWeight, 10) >= 700);
        return { required: large ? 3 : 4.5 };
      }, undefined, { timeout: 5_000 }).catch(() => null);
      const sample = measured
        ? await element.evaluate(measureRenderedContrast, undefined, { timeout: 5_000 }).catch(() => null)
        : null;
      const required = measured?.required ?? 4.5;
      if (!sample || sample.gradient || sample.ratio < required) {
        findings.push({ ...finding, ratio: sample && !sample.gradient ? Math.round(sample.ratio * 100) / 100 : null, required });
      }
    }
  }
  return findings;
}

async function visit(page: Page, route: string): Promise<void> {
  await page.goto(route);
  await page.waitForLoadState('networkidle');
  await waitForDataLoad(page, 30000);
  const main = page.locator('main');
  await expect(main).toBeVisible();
  await waitForFiniteAnimations(main);
}

async function waitForFiniteAnimations(locator: Locator): Promise<void> {
  await locator.evaluate(async (element) => {
    const finiteAnimations = element.getAnimations({ subtree: true }).filter((animation) => (
      animation.effect?.getComputedTiming().iterations !== Infinity
    ));
    await Promise.all(finiteAnimations.map((animation) => animation.finished.catch(() => undefined)));
  });
}

/**
 * D6 (audit 2026-09-30 §3): text is at least 12px, except the one `text-eyebrow` recipe
 * (11px, uppercase, weight ≥ 600) that labels sections and fields.
 */
async function expectReadableTypography(locator: Locator, label: string): Promise<void> {
  await expect(locator, label).toBeVisible();
  const { fontSize, isEyebrow } = await locator.evaluate((element) => {
    const style = getComputedStyle(element);
    return {
      fontSize: Number.parseFloat(style.fontSize),
      isEyebrow: style.textTransform === 'uppercase' && Number.parseInt(style.fontWeight, 10) >= 600,
    };
  });
  expect(fontSize, `${label} font-size`).toBeGreaterThanOrEqual(isEyebrow ? 11 : 12);
}

async function settledComputedColors(locator: Locator, label: string, maintainHover = false): Promise<{ background: string; foreground: string }> {
  let previous = '';
  let stableSamples = 0;
  await expect.poll(async () => {
    // Async dialog content can move a correctly hovered footer away from the
    // stationary pointer. Sample the requested interaction state, not a stable
    // but unhovered colour after that layout shift.
    if (maintainHover && !await locator.evaluate(element => element.matches(':hover'))) {
      await locator.hover({ timeout: 1_000 });
    }
    const sample = await locator.evaluate((element) => {
      const style = getComputedStyle(element);
      return { hovered: element.matches(':hover'), background: style.backgroundColor, foreground: style.color };
    });
    const current = JSON.stringify({ background: sample.background, foreground: sample.foreground });
    stableSamples = (!maintainHover || sample.hovered) && current === previous ? stableSamples + 1 : 0;
    previous = current;
    return stableSamples;
  }, { intervals: [100, 100, 100, 100], message: `${label} computed hover colors settle`, timeout: 3_000 })
    .toBeGreaterThanOrEqual(2);
  return JSON.parse(previous) as { background: string; foreground: string };
}

async function expectCanonicalInteractiveCardHover(page: Page, card: Locator, label: string): Promise<void> {
  await expect(card, label).toBeVisible();
  await page.mouse.move(0, 0);
  await expect.poll(() => card.evaluate((element) => element.matches(':hover'))).toBe(false);
  const normal = await settledComputedColors(card, `${label} normal`);
  const glass = await resolveThemeColor(page, 'backgroundColor', 'hsl(var(--glass))');
  const glassHover = await resolveThemeColor(page, 'backgroundColor', 'hsl(var(--glass-hover))');
  expect(await page.evaluate(normalizeComputedColor, normal.background))
    .toBe(await page.evaluate(normalizeComputedColor, glass));
  expect(await card.evaluate((element) => getComputedStyle(element).transitionProperty)).not.toContain('all');
  await card.hover();
  await expect.poll(() => card.evaluate((element) => element.matches(':hover'))).toBe(true);
  const hover = await settledComputedColors(card, `${label} hover`, true);
  expect(await page.evaluate(normalizeComputedColor, hover.background), `${label} exact glass-hover token`)
    .toBe(await page.evaluate(normalizeComputedColor, glassHover));
  expect(hover.background, `${label} observable hover color`).not.toBe(normal.background);
  expect(await renderedContrast(card.getByRole('heading').first()), `${label} hovered heading contrast`)
    .toBeGreaterThanOrEqual(4.5);
  const reducedMotion = await page.evaluate(() => matchMedia('(prefers-reduced-motion: reduce)').matches);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  try {
    expect(await card.evaluate((element) => getComputedStyle(element).transitionProperty)).toBe('none');
    expect(await card.evaluate((element) => getComputedStyle(element).transitionDuration)).toBe('0s');
  } finally {
    await page.emulateMedia({ reducedMotion: reducedMotion ? 'reduce' : 'no-preference' });
  }
}

// `foregroundToken` is the hover foreground of the Button variant under test: the `secondary`
// variant keeps `--secondary-foreground`; an `outline` / `ghost` action (the action vocabulary's
// secondary role, #181/#186) hovers to `--foreground`.
async function expectCanonicalNeutralHover(
  page: Page,
  locator: Locator,
  label: string,
  foregroundToken: '--secondary-foreground' | '--foreground' = '--secondary-foreground',
): Promise<void> {
  await expect(locator, label).toBeVisible();
  await page.mouse.move(0, 0);
  await expect.poll(() => locator.evaluate((element) => element.matches(':hover')), { message: `${label} leaves hover` }).toBe(false);
  await settledComputedColors(locator, `${label} normal`);
  expect(await renderedContrast(locator), `${label} normal contrast`).toBeGreaterThanOrEqual(4.5);
  // §4.7 secondary recipe (Phase 4): the neutral hover is the theme-aware `tint` at 10%, not a
  // saturated or secondary fill; compare the colour channels and the alpha.
  const semanticBackground = await resolveThemeColor(page, 'backgroundColor', 'hsl(var(--tint) / 0.1)');
  await locator.hover();
  await expect.poll(() => locator.evaluate((element) => element.matches(':hover')), { message: `${label} enters hover` }).toBe(true);
  const hoverColors = await settledComputedColors(locator, label, true);
  expect(await renderedContrast(locator), `${label} hover contrast`).toBeGreaterThanOrEqual(4.5);
  expect(await page.evaluate(normalizeComputedColor, hoverColors.background), `${label} semantic hover background`)
    .toBe(await page.evaluate(normalizeComputedColor, semanticBackground));
  expect(hoverColors.foreground, `${label} semantic hover foreground`)
    .toBe(await resolveThemeColor(page, 'color', `hsl(var(${foregroundToken}))`));
}

async function expectCanonicalActiveViewHover(page: Page, locator: Locator, label: string): Promise<void> {
  await expect(locator, label).toBeVisible();
  await expect(locator, `${label} active state`).toHaveAttribute('aria-pressed', 'true');
  await page.mouse.move(0, 0);
  await locator.hover();
  const hoverColors = await settledComputedColors(locator, label, true);
  expect(await renderedContrast(locator), `${label} settled hover contrast`).toBeGreaterThanOrEqual(4.5);
  expect(hoverColors.background, `${label} settled hover background`)
    .toBe(await resolveThemeColor(page, 'backgroundColor', 'hsl(var(--accent))'));
  expect(hoverColors.foreground, `${label} settled hover foreground`)
    .toBe(await resolveThemeColor(page, 'color', 'hsl(var(--accent-foreground))'));
}

async function expectSemanticFocusRing(
  page: Page,
  locator: Locator,
  label: string,
): Promise<void> {
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  for (let tabIndex = 0; tabIndex < 100; tabIndex += 1) {
    await page.keyboard.press('Tab');
    if (await locator.evaluate((element) => document.activeElement === element)) {
      break;
    }
  }
  await expect(locator, label).toBeFocused();
  expect(await locator.evaluate((element) => element.matches(':focus-visible')), `${label} keyboard focus-visible`).toBe(true);
  const ringColor = await resolveThemeColor(page, 'color', 'hsl(var(--ring))');
  await expect.poll(
    () => locator.evaluate((element) => getComputedStyle(element).boxShadow),
    { message: `${label} reaches its computed semantic focus indicator` },
  ).toContain(ringColor);
}

async function expectCitedMutedForegrounds(
  page: Page,
  routes: string[],
  theme: 'riskhub' | 'dark',
): Promise<void> {
  const mutedForeground = await resolveThemeColor(page, 'color', 'hsl(var(--muted-foreground))');

  await visit(page, '/departments');
  // Department cards are the shared `Card as="button"` (glass surface, §4.10).
  const departmentCard = page.locator('main button[data-slot="card"]').first();
  for (const label of ['Risk Register', 'Control Catalog', 'KRIs']) {
    const metadata = departmentCard.getByText(label, { exact: true });
    await expect(metadata, `${theme} Department ${label} metadata`).toBeVisible();
    expect(await metadata.evaluate((element) => getComputedStyle(element).color))
      .toBe(mutedForeground);
  }

  const kriRoute = routes.find((route) => route.startsWith('/kris/'));
  if (!kriRoute) {
    throw new Error(`No KRI detail route was available for the ${theme} muted-foreground check`);
  }
  await visit(page, kriRoute);
  const metadataCard = page.locator('main [data-slot="card"]').filter({
    has: page.getByRole('heading', { name: 'Metadata' }),
  });
  for (const label of ['Unit of Measure', 'Last Updated', 'Status']) {
    const metadata = metadataCard.getByText(label, { exact: true });
    await expect(metadata, `${theme} KRI ${label} metadata`).toBeVisible();
    expect(await metadata.evaluate((element) => getComputedStyle(element).color))
      .toBe(mutedForeground);
  }

  await page.route('**/api/v1/kris/overdue*', async (route) => {
    await route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
  });
  await page.route('**/api/v1/kris/due-soon*', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify([{
        kri_id: theme === 'riskhub' ? 9921 : 9922,
        metric_name: `UX-24 ${theme} KRI`,
        frequency: 'quarterly',
        period_end: '2026-08-31',
        due_date: '2026-09-03',
        days_until_due: 3,
        risk_id: 1,
      }]),
    });
  });
  await visit(page, '/');
  const statusWidget = page.getByRole('region', { name: 'KRI Status' });
  for (const metadata of [
    statusWidget.getByText(/^quarterly$/i),
    // The link targets the active tab and describes its filter.
    statusWidget.getByRole('link', { name: /^View upcoming KRIs$/i }),
  ]) {
    await expect(metadata, `${theme} KRI status metadata`).toBeVisible();
    expect(await metadata.evaluate((element) => getComputedStyle(element).color))
      .toBe(mutedForeground);
  }
}

test('hover sampling retains the interaction when async content moves its target', async ({ page }) => {
  await page.setContent(`<!doctype html>
    <style>
      button { position: absolute; left: 20px; top: 20px; background: rgb(255, 255, 255); color: rgb(0, 0, 0); }
      button:hover { background: rgb(0, 0, 0); color: rgb(255, 255, 255); }
    </style>
    <button type="button">Moving footer</button>
    <script>
      const button = document.querySelector('button');
      button.dataset.enters = '0';
      button.dataset.leaves = '0';
      button.addEventListener('mouseleave', () => {
        button.dataset.leaves = String(Number(button.dataset.leaves) + 1);
      });
      button.addEventListener('mouseenter', () => {
        button.dataset.enters = String(Number(button.dataset.enters) + 1);
        if (button.dataset.enters === '1') setTimeout(() => { button.style.top = '200px'; }, 50);
      });
    </script>
  `);
  // Match the application's standards mode: bare :hover has link-only quirks
  // semantics without a doctype, even while button:hover styles still apply.
  expect(await page.evaluate(() => document.compatMode)).toBe('CSS1Compat');
  const button = page.getByRole('button', { name: 'Moving footer' });
  await button.hover();
  await expect.poll(() => button.evaluate(element => element.getBoundingClientRect().top)).toBe(200);
  // Layout alone can retain Chromium's cached :hover. Force a hit-test at the
  // original position, then prove the helper starts from genuinely lost hover.
  await page.mouse.move(21, 21);
  await expect.poll(() => button.evaluate(element => element.matches(':hover'))).toBe(false);
  expect(Number(await button.getAttribute('data-leaves'))).toBeGreaterThanOrEqual(1);
  const colors = await settledComputedColors(button, 'moving footer', true);
  expect(colors).toEqual({ background: 'rgb(0, 0, 0)', foreground: 'rgb(255, 255, 255)' });
  expect(await button.evaluate(element => element.matches(':hover'))).toBe(true);
  expect(Number(await button.getAttribute('data-enters'))).toBeGreaterThanOrEqual(2);
});

test.describe('UX-24 audited theme matrix', () => {
  for (const theme of THEMES) {
    test(`keeps migrated Button hover pairs readable and semantic in ${theme}`, async ({ page }) => {
      test.setTimeout(180_000);
      await page.setViewportSize({ width: 1440, height: 900 });
      await seedTheme(page, theme);
      await loginAsDemoUser(page, DEMO_ACCOUNTS.RISK_MANAGER);
      const routes = await resolveAuditRoutes(page);
      const assetRoute = routes.find((route) => route.startsWith('/assets/'));
      const riskRoute = routes.find((route) => route.startsWith('/risks/'));
      expect(assetRoute).toBeTruthy();
      expect(riskRoute).toBeTruthy();

      await visit(page, assetRoute!);
      await page.getByTestId('asset-detail-archive').click();
      await expectCanonicalNeutralHover(
        page,
        page.getByRole('alertdialog').getByRole('button', { name: /cancel/i }),
        `${theme} Confirm cancel`,
      );

      await visit(page, riskRoute!);
      const suggestionsResponse = page.waitForResponse(response => {
        const url = new URL(response.url());
        return response.request().method() === 'GET'
          && url.pathname.replace(/\/$/, '') === '/api/v1/controls'
          && url.searchParams.get('limit') === '20'
          && jsonObject(JSON.parse(url.searchParams.get('filters') ?? '{}')).lifecycle === 'active';
      });
      await page.getByRole('button', { name: /link existing/i }).first().click();
      expect((await suggestionsResponse).status()).toBe(200);
      const linkDialog = page.getByTestId('link-management-dialog');
      await expect(linkDialog.getByText(/^[1-9]\d* items?$/)).toBeVisible();
      await waitForFiniteAnimations(linkDialog);
      await expectCanonicalNeutralHover(
        page,
        linkDialog.getByRole('button', { name: /close/i }).last(),
        `${theme} Link Management footer`,
      );

      await visit(page, '/risks');
      await expectCanonicalActiveViewHover(page, page.getByTestId('risks-view-all'), `${theme} active register view`);
      await page.getByTestId('risks-lifecycle-filter-trigger').click();
      await page.getByTestId('risks-lifecycle-filter-option-archived').click();
      await expectCanonicalNeutralHover(page, page.getByTestId('risks-export-button'), `${theme} register export`);
      const chip = page.locator('[data-testid^="risks-filter-chip-"]').first();
      await expectCanonicalNeutralHover(page, chip.getByRole('button'), `${theme} toolbar chip remove`);
      await expectCanonicalNeutralHover(page, page.getByTestId('risks-clear-filters'), `${theme} toolbar Clear all`);

      const activeVendor = await getVendorByRegistration(E2E_VENDORS.ACTIVE_PRIMARY.registration_id);
      const archivedVendor = await getVendorByRegistration(E2E_VENDORS.INACTIVE_RESTORE_TARGET.registration_id);
      expect(activeVendor?.id).toBeTruthy();
      expect(archivedVendor?.id).toBeTruthy();
      await visit(page, `/vendors/${activeVendor!.id}`);
      const archive = page.getByRole('button', { name: /^archive$/i });
      await expect(archive, `${theme} Vendor archive`).toBeVisible();
      expect(await renderedContrast(archive), `${theme} Vendor archive normal contrast`).toBeGreaterThanOrEqual(4.5);
      await archive.hover();
      await settledComputedColors(archive, `${theme} Vendor archive`);
      expect(await renderedContrast(archive), `${theme} Vendor archive hover contrast`).toBeGreaterThanOrEqual(4.5);
      await visit(page, `/vendors/${archivedVendor!.id}`);
      await expectCanonicalNeutralHover(
        page,
        page.getByRole('button', { name: /unarchive/i }),
        `${theme} Vendor restore`,
        // Restore is a labelled `outline` secondary detail action (ui README "Action vocabulary").
        '--foreground',
      );

      await visit(page, '/departments');
      await expectCanonicalInteractiveCardHover(page, page.locator('main button[data-slot="card"]').first(), `${theme} Department card`);

      await logout(page);
      await loginAsDemoUser(page, DEMO_ACCOUNTS.ADMIN);
      await visit(page, '/admin');
      await page.getByRole('tab', { name: /active sessions/i }).click();
      await expectCanonicalNeutralHover(
        page,
        page.getByRole('button', { name: /check ad|zkontrolovat ad/i }),
        `${theme} Sessions directory check`,
      );
    });
  }

  for (const theme of THEMES) {
    for (const viewport of VIEWPORTS) {
      test(`has zero rendered contrast violations in ${theme} at ${viewport.width}px`, async ({ page }, testInfo: TestInfo) => {
        test.setTimeout(8 * 60 * 1000);
        await page.setViewportSize(viewport);
        await seedTheme(page, theme);
        await loginAsDemoUser(page, DEMO_ACCOUNTS.CRO);
        const routes = await resolveAuditRoutes(page);
        const findings: Array<{ route: string; violations: unknown[] }> = [];
        const unresolved: Record<string, IncompleteContrastFinding[]> = {};
        const audit = async (route: string) => {
          // This is an additive contrast-only matrix. The existing strict Axe
          // suites continue to run every pinned WCAG rule without exclusions.
          const result = await new AxeBuilder({ page }).withRules(['color-contrast']).analyze();
          if (result.violations.length > 0) {
            findings.push({ route, violations: result.violations });
          }
          unresolved[routeKey(route)] = await measuredIncompleteContrast(page, result);
        };

        for (const route of routes) {
          await visit(page, route);
          await audit(route);
        }

        await logout(page);
        await loginAsDemoUser(page, DEMO_ACCOUNTS.ADMIN);
        await visit(page, ADMIN_AUDIT_ROUTE);
        await audit(ADMIN_AUDIT_ROUTE);

        await testInfo.attach(`theme-contrast-${theme}-${viewport.width}`, {
          body: JSON.stringify({ violations: findings, unresolvedIncomplete: unresolved }, null, 2),
          contentType: 'application/json',
        });
        expect(findings, JSON.stringify(findings, null, 2)).toEqual([]);

        const matrixKey = `${theme}@${viewport.width}`;
        const counts = Object.fromEntries(Object.entries(unresolved).map(([route, nodes]) => [route, nodes.length]));
        const comparison = compareIncompleteCounts(readIncompleteBaseline()?.matrix[matrixKey] ?? {}, counts);
        if (UPDATE_CONTRAST_BASELINE) {
          expect(testInfo.config.workers, 'UPDATE_CONTRAST_BASELINE must run with --workers=1').toBe(1);
          if (!FORCE_CONTRAST_BASELINE) {
            expect(comparison.raised, `${matrixKey}: UPDATE_CONTRAST_BASELINE=1 only lowers counts; use =force for a reviewed increase`)
              .toEqual([]);
          }
          writeIncompleteBaseline(matrixKey, counts);
          return;
        }
        expect.soft(
          comparison.raised,
          `${matrixKey}: unresolved axe-incomplete contrast nodes rose above the baseline: ${JSON.stringify(unresolved, null, 2)}`,
        ).toEqual([]);
        expect.soft(
          comparison.unrecorded,
          `${matrixKey}: unresolved counts fell below the baseline; record the improvement with `
            + '`UPDATE_CONTRAST_BASELINE=1 … theme-contrast-matrix.spec.ts --workers=1`',
        ).toEqual([]);
      });
    }
  }

  test('drives rendered glass surfaces from the active theme tokens', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await loginAsDemoUser(page, DEMO_ACCOUNTS.CRO);
    await visit(page, '/settings');
    await page.getByTestId('settings-tab-appearance').click();
    await page.getByTestId('theme-dark').click();
    await expect(page.locator('html')).toHaveClass(/theme-dark/);
    const profileTab = page.getByTestId('settings-tab-profile');
    await profileTab.click();
    await expect(profileTab).toHaveAttribute('aria-selected', 'true');

    // #187: the Settings panel surface is the shared `Card` inside the tab panel.
    // Resolve it inside the Profile panel only: the Appearance panel's Card unmounts on the tab switch.
    const profilePanel = page.locator(`[role="tabpanel"][aria-labelledby="${await profileTab.getAttribute('id')}"]`);
    await expect(profilePanel).toBeVisible();
    const surface = profilePanel.locator(':scope > [data-slot="card"]');
    await expect(surface).toHaveCount(1);
    await expect(surface).toBeVisible();
    const glassColor = await resolveThemeColor(page, 'backgroundColor', 'hsl(var(--glass))');
    await expect.poll(
      () => surface.evaluate((element) => getComputedStyle(element).backgroundColor),
      { message: 'Settings Profile panel Card uses the theme glass surface' },
    ).toBe(glassColor);

    // #187: a selected content tab is the accent underline with the accent text role.
    const activeSettingsTab = profileTab;
    const accentText = await resolveThemeColor(page, 'color', 'hsl(var(--accent-text))');
    const accentBorder = await resolveThemeColor(page, 'color', 'hsl(var(--accent))');
    await expect.poll(
      () => activeSettingsTab.evaluate((element) => getComputedStyle(element).color),
      { message: 'active Settings tab uses the settled accent text' },
    ).toBe(accentText);
    expect(await activeSettingsTab.evaluate((element) => getComputedStyle(element).borderBottomColor))
      .toBe(accentBorder);

    const routes = await resolveAuditRoutes(page);
    const vendorRoute = routes.find((route) => route.startsWith('/vendors/'));
    if (!vendorRoute) {
      throw new Error('No vendor detail route was available for the theme-token check');
    }
    await visit(page, vendorRoute);
    // D13: the vendor route's static sections are the shared (non-interactive) `Card`.
    const vendorStaticCard = page.locator('main [data-testid="vendor-overview"]').first();
    await expect(vendorStaticCard).toBeVisible();
    const vendorBefore = await vendorStaticCard.evaluate((element) => {
      const style = getComputedStyle(element);
      return { backgroundColor: style.backgroundColor, transitionDuration: style.transitionDuration };
    });
    const vendorGlassColor = await resolveThemeColor(page, 'backgroundColor', 'hsl(var(--glass))');
    expect(vendorBefore.backgroundColor).toBe(vendorGlassColor);
    // A static Card never animates (no `interactive-card` transition).
    expect(vendorBefore.transitionDuration).toBe('0s');
    await vendorStaticCard.hover();
    expect(await vendorStaticCard.evaluate((element) => getComputedStyle(element).backgroundColor))
      .toBe(vendorBefore.backgroundColor);

    await expectCitedMutedForegrounds(page, routes, 'dark');
    await visit(page, '/settings');
    await page.getByTestId('settings-tab-appearance').click();
    await page.getByTestId('theme-riskhub').click();
    await expect(page.locator('html')).toHaveClass(/theme-riskhub/);
    await expectCitedMutedForegrounds(page, routes, 'riskhub');
  });

  test('renders every risk-score matrix band with its semantic computed color', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await seedTheme(page, 'riskhub');
    await loginAsDemoUser(page, DEMO_ACCOUNTS.CRO);
    const routes = await resolveAuditRoutes(page);
    const riskRoute = routes.find((route) => route.startsWith('/risks/'));
    if (!riskRoute) {
      throw new Error('No risk detail route was available for the semantic color check');
    }
    await visit(page, riskRoute);

    const grossRiskMatrix = page.getByRole('group', { name: 'Gross Risk' });
    // D1 (ADR-015 Addendum 1): low → success, medium → warning, high → severity-high,
    // critical → destructive; blue (`info`) never encodes severity.
    const semanticBands = [
      { selector: '.bg-success\\/40', token: '--success' },
      { selector: '.bg-warning\\/40', token: '--warning' },
      { selector: '.bg-severity-high\\/40', token: '--severity-high' },
      { selector: '.bg-destructive\\/40', token: '--destructive' },
    ] as const;

    for (const band of semanticBands) {
      const cell = grossRiskMatrix.locator(band.selector).first();
      await expect(cell).toBeVisible();
      const semanticColor = await resolveThemeColor(
        page,
        'backgroundColor',
        `hsl(var(${band.token}) / 0.4)`,
      );
      expect(await readComputedColor(cell, 'backgroundColor'))
        .toBe(await page.evaluate(normalizeComputedColor, semanticColor));
    }
  });

  test('keeps audited state typography readable and card motion semantics honest', async ({ page }) => {
    test.setTimeout(8 * 60 * 1000);
    await page.setViewportSize({ width: 1440, height: 900 });
    await seedTheme(page, 'light');
    await loginAsDemoUser(page, DEMO_ACCOUNTS.CRO);
    const routes = await resolveAuditRoutes(page);

    const sidebarGroupLabels = page.getByRole('navigation', { name: 'Primary navigation' })
      .locator('p[id^="sidebar-group-"]');
    await expect(sidebarGroupLabels).toHaveText(['Overview', 'Registers', 'ICT Register', 'Administration']);
    for (let index = 0; index < await sidebarGroupLabels.count(); index += 1) {
      await expectReadableTypography(sidebarGroupLabels.nth(index), `sidebar group ${index + 1}`);
    }

    await visit(page, '/departments');
    const departmentHeading = page.locator('main button').getByRole('heading').first();
    await expectReadableTypography(departmentHeading, 'department card heading');
    const lightForeground = await resolveThemeColor(page, 'color', 'hsl(var(--foreground))');
    const lightMutedForeground = await resolveThemeColor(page, 'color', 'hsl(var(--muted-foreground))');
    const lightAccentText = await resolveThemeColor(page, 'color', 'hsl(var(--accent-text))');
    const lightSecondaryForeground = await resolveThemeColor(page, 'color', 'hsl(var(--secondary-foreground))');
    // §4.7 secondary recipe: the hover surface is the neutral tint at 10%.
    const lightSecondaryHover = await page.evaluate(normalizeComputedColor,
      await resolveThemeColor(page, 'backgroundColor', 'hsl(var(--tint) / 0.1)'));
    const lightAccent = await resolveThemeColor(page, 'backgroundColor', 'hsl(var(--accent))');
    const lightWarningText = await resolveThemeColor(page, 'color', 'hsl(var(--warning-text))');
    expect(await departmentHeading.evaluate((element) => getComputedStyle(element).color))
      .toBe(lightForeground);

    const kriRoute = routes.find((route) => route.startsWith('/kris/'));
    if (!kriRoute) {
      throw new Error('No KRI detail route was available for the typography state check');
    }
    await visit(page, kriRoute);
    const currentValueCard = page.locator('main [data-slot="card"]').filter({ hasText: 'Current Value' }).first();
    const currentValueHeading = currentValueCard.getByRole('heading', { name: 'Current Value' });
    await expectReadableTypography(currentValueHeading, 'KRI current-value heading');
    expect(await currentValueHeading.evaluate((element) => getComputedStyle(element).color))
      .toBe(lightForeground);
    const limitRange = currentValueCard.getByText(/^Limits: /);
    await expect(limitRange).toHaveCount(1);
    await expectReadableTypography(limitRange, 'KRI limits range');
    expect(await limitRange.evaluate((element) => getComputedStyle(element).color))
      .toBe(lightMutedForeground);

    await page.route('**/api/v1/kris/overdue*', async (route) => {
      await route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
    });
    await page.route('**/api/v1/kris/due-soon*', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([{
          kri_id: 9901,
          metric_name: 'UX-24 Due Soon KRI',
          frequency: 'quarterly',
          period_end: '2026-08-31',
          due_date: '2026-09-03',
          days_until_due: 3,
          risk_id: 1,
        }]),
      });
    });
    await visit(page, '/');
    const kriStatusWidget = page.getByRole('region', { name: 'KRI Status' });
    const dueSoonCard = kriStatusWidget;
    const kriStatusHeading = kriStatusWidget.getByRole('heading', { name: 'KRI Status' });
    // W9: the KRI row title is text inside the row link, not a heading.
    const dueSoonHeading = kriStatusWidget.getByText('UX-24 Due Soon KRI', { exact: true });
    expect(await kriStatusHeading.evaluate((element) => getComputedStyle(element).color))
      .toBe(lightForeground);
    expect(await dueSoonHeading.evaluate((element) => getComputedStyle(element).color))
      .toBe(lightForeground);
    const dueStateLabel = dueSoonCard.getByText(/3 days/i).first();
    await expectReadableTypography(dueStateLabel, 'KRI due-state label');
    expect(await dueStateLabel.evaluate((element) => getComputedStyle(element).color))
      .toBe(lightWarningText);
    await expectReadableTypography(dueSoonCard.getByText(/^quarterly$/i), 'KRI frequency label');
    await expectReadableTypography(dueSoonCard.getByRole('link', { name: /^View upcoming KRIs$/i }), 'KRI upcoming action');
    // D8 / #187: the status views are the shared content Tabs primitive (compact density, role="tab").
    const upcomingTab = kriStatusWidget.getByRole('tab', { name: 'Upcoming', exact: true });
    const overdueTab = kriStatusWidget.getByRole('tab', { name: 'Overdue', exact: true });
    expect(await overdueTab.evaluate((element) => getComputedStyle(element).color))
      .toBe(lightMutedForeground);
    await overdueTab.hover();
    await expect.poll(
      () => overdueTab.evaluate((element) => getComputedStyle(element).color),
      { message: 'inactive KRI status tab reaches the readable hover foreground' },
    ).toBe(lightForeground);
    await overdueTab.click();
    await expect(kriStatusWidget.getByRole('link', { name: /^View all overdue$/i })).toBeVisible();
    await page.mouse.move(0, 0);
    await expect.poll(
      () => overdueTab.evaluate((element) => getComputedStyle(element).borderBottomColor),
      { message: 'selected overdue tab reaches the accent underline' },
    ).toBe(lightAccent);
    await expect.poll(
      () => overdueTab.evaluate((element) => getComputedStyle(element).color),
      { message: 'selected overdue tab reaches the accent text role' },
    ).toBe(lightAccentText);
    // The selected tab keeps the accent underline and accent text under hover (README "Tabs").
    await overdueTab.hover();
    await expect.poll(
      () => overdueTab.evaluate((element) => element.matches(':hover')),
    ).toBe(true);
    // Read only after any hover transition has run, so a transient start colour cannot pass.
    const hoveredSelected = await overdueTab.evaluate(async (element) => {
      await Promise.all(element.getAnimations().map((animation) => animation.finished.catch(() => undefined)));
      const style = getComputedStyle(element);
      return { color: style.color, underline: style.borderBottomColor };
    });
    expect(hoveredSelected.color, 'hovered selected overdue tab keeps the accent text role').toBe(lightAccentText);
    expect(hoveredSelected.underline, 'hovered selected overdue tab keeps the accent underline').toBe(lightAccent);
    await upcomingTab.click();
    // The KPI card navigates, so it is one link (W9); its value is the last text line.
    const dashboardStatCard = page.getByRole('link', { name: /Total Controls/i });
    expect(await dashboardStatCard.evaluate((element) => element.tagName)).toBe('A');
    const dashboardStatValue = dashboardStatCard.locator('p').last();
    expect(await dashboardStatValue.evaluate((element) => getComputedStyle(element).color))
      .toBe(lightForeground);
    await expect(dashboardStatCard.getByText('Live', { exact: true })).toHaveCount(0);
    const controlAnalyticsHeading = page.getByRole('heading', { name: 'Control Analytics' });
    expect(await controlAnalyticsHeading.evaluate((element) => getComputedStyle(element).color))
      .toBe(lightForeground);
    await page.mouse.move(0, 0);
    const lightGlass = await resolveThemeColor(page, 'backgroundColor', 'hsl(var(--glass))');
    await expect.poll(
      () => dashboardStatCard.evaluate((element) => getComputedStyle(element).backgroundColor),
      { message: 'Dashboard action card returns to its resting surface' },
    ).toBe(lightGlass);
    const dashboardCardBefore = await dashboardStatCard.evaluate((element) => ({
      backgroundColor: getComputedStyle(element).backgroundColor,
      transitionProperty: getComputedStyle(element).transitionProperty,
    }));
    expect(dashboardCardBefore.transitionProperty).not.toContain('all');
    await expectSemanticFocusRing(page, dashboardStatCard, 'Dashboard summary action card');
    await dashboardStatCard.hover();
    await expect.poll(
      () => dashboardStatCard.evaluate((element) => getComputedStyle(element).backgroundColor),
      { message: 'Dashboard action card reaches its named hover surface' },
    ).not.toBe(dashboardCardBefore.backgroundColor);
    await dashboardStatCard.focus();
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/\/controls$/);

    const riskRoute = routes.find((route) => route.startsWith('/risks/'));
    if (!riskRoute) {
      throw new Error('No risk detail route was available for the link-confirmation check');
    }
    const riskId = Number(riskRoute.split('/').pop());
    await page.route((url) => url.pathname === `/api/v1/risks/${riskId}`, async (route, request) => {
      if (request.method() !== 'GET') {
        await route.continue();
        return;
      }
      const response = await route.fetch();
      const risk = await response.json() as Record<string, unknown>;
      risk.category = 'UX-24 Category';
      risk.process = 'UX-24 Process';
      risk.subprocess = 'UX-24 Subprocess';
      risk.is_priority = false;
      risk.owner = { id: 9907, name: 'UX-24 Risk Owner', email: 'ux24.owner@example.test' };
      risk.department = { id: 9908, name: 'UX-24 Risk Department', code: 'UX24' };
      await route.fulfill({ response, json: risk });
    });
    await page.route('**/api/v1/risks/*/controls', async (route, request) => {
      if (request.method() !== 'GET') {
        await route.continue();
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([{
          id: 9903,
          control_id: 9903,
          risk_id: riskId,
          effectiveness: 'high',
          notes: 'Deterministic ControlGaugeCard fixture.',
          created_at: '2026-08-28T00:00:00Z',
          control: {
            id: 9903,
            name: 'UX-24 Control Gauge',
            frequency: 'quarterly',
            risk_level: 4,
            status: 'active',
            is_archived: false,
            monitoring_status: 'passed',
          },
        }]),
      });
    });
    await page.route('**/api/v1/controls?*', async (route, request) => {
      if (request.method() !== 'GET') {
        await route.continue();
        return;
      }
      const capabilities = {
        can_read: true,
        can_update: false,
        can_update_sensitive_fields: false,
        can_request_update_approval: false,
        can_archive_immediately: false,
        can_request_archive_approval: false,
        can_restore: true,
        can_log_execution: false,
        can_view_executions: true,
        can_link_risk: false,
        can_unlink_risk: false,
        can_view_linked_risks: true,
        can_view_linked_vendors: true,
        can_create_issue: false,
        has_pending_delete_approval: false,
        has_pending_update_approval: false,
        requires_privileged_update_approval: false,
        requires_privileged_delete_approval: false,
        is_archived: true,
        is_executable: false,
      };
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          items: [{
            id: 9906,
            name: 'UX-24 Link Search Control',
            description: 'Deterministic Link Management typography fixture.',
            frequency: 'quarterly',
            risk_level: 3,
            status: 'inactive',
            is_archived: true,
            control_form: 'manual',
            control_owner_name: 'UX-24 Control Owner',
            capabilities,
          }],
          total: 1,
          offset: 0,
          limit: 20,
        }),
      });
    });
    await visit(page, riskRoute);
    const riskBackButton = page.getByRole('button', { name: 'Back to risks' });
    await riskBackButton.hover();
    await expect.poll(
      () => riskBackButton.evaluate((element) => getComputedStyle(element).color),
      { message: 'Risk detail Back action reaches the readable hover foreground' },
    ).toBe(lightSecondaryForeground);
    await expect.poll(
      () => readComputedColor(riskBackButton, 'backgroundColor'),
      { message: 'Risk detail Back action reaches the secondary hover surface' },
    ).toBe(lightSecondaryHover);
    const classificationCard = page.locator('main [data-slot="card"]').filter({
      has: page.getByRole('heading', { name: 'Classification' }),
    });
    const ownershipCard = page.locator('main [data-slot="card"]').filter({
      has: page.getByRole('heading', { name: 'Ownership' }),
    });
    const connectionsCard = page.locator('main [data-slot="card"]').filter({
      has: page.getByRole('heading', { name: 'Connections' }),
    });
    for (const heading of [
      classificationCard.getByRole('heading', { name: 'Classification' }),
      ownershipCard.getByRole('heading', { name: 'Ownership' }),
      connectionsCard.getByRole('heading', { name: 'Connections' }),
      page.getByRole('heading', { name: 'Risk Appetite Indicators' }),
    ]) {
      expect(await heading.evaluate((element) => getComputedStyle(element).color))
        .toBe(lightForeground);
    }
    for (const value of [
      classificationCard.getByText('UX-24 Category', { exact: true }),
      classificationCard.getByText('UX-24 Process', { exact: true }),
      ownershipCard.getByText('UX-24 Risk Owner', { exact: true }),
      ownershipCard.getByText('UX-24 Risk Department', { exact: true }),
    ]) {
      expect(await value.evaluate((element) => getComputedStyle(element).color))
        .toBe(lightForeground);
    }
    for (const value of [
      classificationCard.getByText('UX-24 Subprocess', { exact: true }),
      classificationCard.getByText('No', { exact: true }),
      ownershipCard.getByText('ux24.owner@example.test', { exact: true }),
      ownershipCard.getByText('UX24', { exact: true }),
    ]) {
      expect(await value.evaluate((element) => getComputedStyle(element).color))
        .toBe(lightMutedForeground);
    }
    for (const connectionLabel of ['Mitigating Controls', 'Risk Appetite Indicators', 'Linked Vendors']) {
      const connectionValue = connectionsCard.getByText(connectionLabel, { exact: true }).locator('..').locator('span').last();
      expect(await connectionValue.evaluate((element) => getComputedStyle(element).color))
        .toBe(lightForeground);
    }
    // #188: a linked control is a compact RelatedRecordSummary, an `article` whose title button
    // stretches over the card (one action, no heading nested in a button; D1: the
    // identifier is its own element and the action's description, never part of its name).
    const controlGaugeAction = page.getByRole('button', { name: 'UX-24 Control Gauge' });
    const controlGaugeCard = page.getByRole('article').filter({ has: controlGaugeAction });
    await expect(controlGaugeAction).toBeVisible();
    expect(await controlGaugeAction.evaluate((element) => element.tagName)).toBe('BUTTON');
    const controlGaugeTitle = controlGaugeCard.getByRole('heading', { name: 'UX-24 Control Gauge' });
    expect(await controlGaugeTitle.evaluate((element) => getComputedStyle(element).color))
      .toBe(lightForeground);
    const controlGaugeMetadata = [
      controlGaugeCard.getByText('Control', { exact: true }),
      controlGaugeCard.getByRole('term').filter({ hasText: /^Frequency$/ }),
      controlGaugeCard.getByRole('term').filter({ hasText: /^Effectiveness$/ }),
    ];
    for (const metadata of controlGaugeMetadata) {
      await expectReadableTypography(metadata, 'Control gauge metadata');
      expect(await metadata.evaluate((element) => getComputedStyle(element).color))
        .toBe(lightMutedForeground);
    }
    const controlGaugeFrequency = controlGaugeCard.getByRole('definition').filter({ hasText: /^quarterly$/i });
    await expectReadableTypography(controlGaugeFrequency, 'Control gauge frequency value');
    expect(await controlGaugeFrequency.evaluate((element) => getComputedStyle(element).color))
      .toBe(lightForeground);
    await expectReadableTypography(
      controlGaugeCard.getByRole('definition').getByText(/^high$/i),
      'Control gauge effectiveness badge',
    );
    const controlGaugeValue = controlGaugeCard.locator('div').filter({ hasText: /^4\s*\/\s*5$/ }).last();
    await expectReadableTypography(controlGaugeValue, 'Control gauge value');
    expect(await controlGaugeValue.evaluate((element) => getComputedStyle(element).color))
      .toBe(lightForeground);
    const successGaugeZone = await page.evaluate(normalizeComputedColor,
      await resolveThemeColor(page, 'color', 'hsl(var(--success) / 0.2)'));
    expect(await readComputedColor(controlGaugeCard.locator('svg rect').nth(1), 'color')).toBe(successGaugeZone);
    await expectSemanticFocusRing(page, controlGaugeAction, 'Control gauge card');
    // W8: "Add KRI" is an outline Button (foreground text), not an accent-text link look.
    const addKriButton = page.getByRole('button', { name: /Add KRI/i });
    expect(await addKriButton.evaluate((element) => getComputedStyle(element).color))
      .toBe(lightForeground);
    await page.getByRole('button', { name: /Link existing/i }).first().click();
    const linkDialog = page.getByTestId('link-management-dialog');
    await expect(linkDialog).toBeVisible();
    await expectReadableTypography(
      linkDialog.getByRole('heading', { name: 'Find a control to link' }),
      'Link Search panel heading',
    );
    await expectReadableTypography(linkDialog.getByText('Filter', { exact: true }), 'Link Search filter heading');
    await expectReadableTypography(
      linkDialog.getByText('Initial suggestions', { exact: true }),
      'Link Search results heading',
    );
    await expectReadableTypography(linkDialog.getByText('1 item', { exact: true }), 'Link Search result count');
    const suggestions = linkDialog.getByText('Initial suggestions', { exact: true }).locator('..').locator('..');
    const linkSearchResult = suggestions.getByRole('button', { name: /UX-24 Link Search Control/i });
    await expectReadableTypography(linkSearchResult.getByText('Archived', { exact: true }), 'Link result Archived badge');
    await expectReadableTypography(
      linkSearchResult.getByText('UX-24 Control Owner', { exact: true }),
      'Link result business metadata',
    );
    await expectReadableTypography(linkSearchResult.getByText('Level', { exact: true }), 'Link result Level label');
    await expectReadableTypography(linkSearchResult.getByText('3/5', { exact: true }), 'Link result Level value');
    await expectReadableTypography(linkSearchResult.getByText('Freq', { exact: true }), 'Link result Freq label');
    await expectReadableTypography(linkSearchResult.getByText(/^quarterly$/i), 'Link result Freq value');
    await expectReadableTypography(suggestions.getByRole('button', { name: /Unarchive/i }), 'Link result action');
    await waitForFiniteAnimations(linkDialog);
    const linkSearchStateAxe = await new AxeBuilder({ page })
      .include('[data-testid="link-management-dialog"]')
      .withRules(['color-contrast'])
      .analyze();
    expect(
      linkSearchStateAxe.violations,
      JSON.stringify(linkSearchStateAxe.violations, null, 2),
    ).toEqual([]);
    const includeArchivedCheckbox = linkDialog.getByRole('checkbox', { name: 'Include archived' });
    await expectReadableTypography(
      linkDialog.getByText('Include archived', { exact: true }),
      'Link Search archived filter',
    );
    await includeArchivedCheckbox.check();
    await expectReadableTypography(linkDialog.getByRole('button', { name: 'Clear' }), 'Link Search clear action');
    await expect(linkSearchResult).toBeVisible();
    await suggestions.getByRole('button').first().click();
    await expectReadableTypography(linkDialog.getByText('Confirm linkage'), 'link confirmation heading');
    await expectReadableTypography(linkDialog.getByText('Owner Information'), 'link owner heading');
    await expectReadableTypography(linkDialog.getByRole('button', { name: 'Change' }), 'link change action');
    await expectReadableTypography(linkDialog.getByRole('button', { name: 'Create link' }), 'create-link action');
    await linkDialog.getByRole('button', { name: /^close$/i }).first().click();
    const manageExistingLinksButton = page.getByRole('button', { name: /Manage existing links/i });
    await manageExistingLinksButton.click();
    const existingLinksDialog = page.getByTestId('link-management-dialog');
    await expect(existingLinksDialog).toBeVisible();
    await expectReadableTypography(existingLinksDialog.getByText('Details', { exact: true }), 'Existing Links heading');
    await expectReadableTypography(
      existingLinksDialog.getByText(/Deterministic ControlGaugeCard fixture/),
      'Existing Link notes',
    );
    await expectReadableTypography(
      existingLinksDialog.getByText(/^high$/i),
      'Existing Link effectiveness',
    );
    await waitForFiniteAnimations(existingLinksDialog);
    const existingLinksStateAxe = await new AxeBuilder({ page })
      .include('[data-testid="link-management-dialog"]')
      .withRules(['color-contrast'])
      .analyze();
    expect(
      existingLinksStateAxe.violations,
      JSON.stringify(existingLinksStateAxe.violations, null, 2),
    ).toEqual([]);
    await existingLinksDialog.getByRole('button', { name: /^close$/i }).first().click();
    await expect(existingLinksDialog).toBeHidden();
    await expect(manageExistingLinksButton).toBeFocused();
    await expectSemanticFocusRing(page, controlGaugeAction, 'Control gauge card after dialog close');
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/\/controls\/9903$/);

    await visit(page, '/approvals?tab=pending');
    const legacyEditCard = page.locator('main [data-slot="card"]').filter({
      hasText: 'E2E test: Sensitive field change on non-priority risk',
    });
    await expect(legacyEditCard).toBeVisible();
    await legacyEditCard.getByRole('button', { name: 'View changes' }).click();
    const legacyChangeField = legacyEditCard
      .getByTestId(/^approval-legacy-changes-/)
      .getByText('Accountable owner', { exact: true });
    await expect(legacyChangeField).toBeVisible();
    await expectReadableTypography(
      legacyChangeField,
      'approval pending-change field',
    );

    const controlRoute = routes.find((route) => route.startsWith('/controls/'));
    if (!controlRoute) {
      throw new Error('No control detail route was available for the typography state check');
    }
    const controlId = Number(controlRoute.split('/').pop());
    await page.route((url) => url.pathname === `/api/v1/controls/${controlId}`, async (route, request) => {
      if (request.method() !== 'GET') {
        await route.continue();
        return;
      }
      const response = await route.fetch();
      const control = await response.json() as Record<string, unknown>;
      control.capabilities = {
        ...(control.capabilities as Record<string, unknown> | undefined),
        can_create_issue: true,
        can_view_executions: true,
      };
      await route.fulfill({ response, json: control });
    });
    await page.route(`**/api/v1/controls/${controlId}/executions`, async (route, request) => {
      if (request.method() !== 'GET') {
        await route.continue();
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([{
          id: 9923,
          control_id: controlId,
          executed_by_id: 9924,
          executed_at: '2026-08-28T08:30:00Z',
          result: 'failed',
          findings: 'UX-24 execution finding',
          evidence_reference: 'UX-24-EVIDENCE',
          notes: 'UX-24 execution notes',
          next_scheduled: '2026-09-05',
          created_at: '2026-08-28T08:30:00Z',
          executed_by: { id: 9924, name: 'UX-24 Executor' },
        }]),
      });
    });
    await visit(page, controlRoute);
    const controlBackButton = page.getByRole('button', { name: 'Back to catalog' });
    await controlBackButton.hover();
    await expect.poll(
      () => controlBackButton.evaluate((element) => getComputedStyle(element).color),
      { message: 'Control detail Back action reaches the readable hover foreground' },
    ).toBe(lightSecondaryForeground);
    await expect.poll(
      () => readComputedColor(controlBackButton, 'backgroundColor'),
      { message: 'Control detail Back action reaches the secondary hover surface' },
    ).toBe(lightSecondaryHover);
    await page.getByRole('tab', { name: 'Execution History' }).click();
    await expect(page.getByRole('heading', { name: 'Execution Audit Trail' })).toBeVisible();
    const logExecutionButton = page.getByRole('button', { name: 'Log execution' });
    await expect(logExecutionButton).toBeVisible();
    await expectReadableTypography(logExecutionButton, 'control log-execution action');
    const executionDisclosure = page.getByRole('button', { name: /UX-24 Executor/i });
    await expect(executionDisclosure).toBeVisible();
    const executor = executionDisclosure.getByText('UX-24 Executor', { exact: true });
    const nextExecution = executionDisclosure.getByText(/Next:/);
    await expectReadableTypography(executor, 'Execution executor metadata');
    await expectReadableTypography(nextExecution, 'Execution next-date metadata');
    expect(await executor.evaluate((element) => getComputedStyle(element).color))
      .toBe(lightMutedForeground);
    expect(await nextExecution.evaluate((element) => getComputedStyle(element).color))
      .toBe(lightAccentText);
    const executionRow = executionDisclosure.locator('..');
    const executionIssueAction = executionRow.getByRole('button', { name: 'New issue' });
    await expectReadableTypography(executionIssueAction, 'Execution New issue action');
    expect(await executionIssueAction.evaluate((element) => getComputedStyle(element).color))
      .toBe(lightForeground);
    await executionDisclosure.click();
    // #185: the expanded execution's subsection headings take the card / subsection title role
    // (foreground), never the muted eyebrow; the evidence reference stays muted supporting text.
    for (const [readableDetail, color] of [
      [page.getByRole('heading', { name: 'Findings & evidence' }), lightForeground],
      [page.getByText('UX-24-EVIDENCE', { exact: true }), lightMutedForeground],
      [page.getByRole('heading', { name: 'Additional notes' }), lightForeground],
    ] as const) {
      await expectReadableTypography(readableDetail, 'Execution expanded detail');
      expect(await readableDetail.evaluate((element) => getComputedStyle(element).color))
        .toBe(color);
    }

    const archivedControl = await getControlByName(E2E_CONTROLS.ARCHIVE_RESTORE_TARGET.name);
    expect(archivedControl?.id, 'archived control typography fixture').toBeTruthy();
    await visit(page, `/controls/${String(archivedControl?.id)}`);
    await expect(page.getByText(/Archived Risks/i)).toBeVisible();
    await expectReadableTypography(page.getByText(/Archived Risks/i), 'archived-risk label');

    await page.route('**/api/v1/dashboard/committee-summary', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          critical_risks_total: 1,
          critical_vendors_total: 1,
          can_view_vendors: true,
          critical_risks: [{
            id: 901,
            risk_id_code: 'UX-24-RISK',
            name: 'UX-24 Critical Risk',
            process: 'Claims',
            description: 'Deterministic typography-state fixture.',
            net_score: 16,
            is_priority: true,
            owner_name: 'Risk Owner',
            department_name: 'Risk',
          }],
          critical_vendors: [{
            id: 902,
            name: 'UX-24 Critical Vendor',
            process: 'Claims Processing',
            subprocess: 'FNOL',
            risk_score_1_5: 4,
            supports_important_core_insurance_function: true,
            dora_relevant: true,
            is_significant_vendor: true,
            outsourcing_owner_name: 'Vendor Owner',
            department_name: 'Operations',
          }],
          department_exposure: [{
            id: 903,
            name: 'UX-24 Operations',
            total_exposure: 12,
            risk_count: 2,
          }],
          recent_activity: [{
            id: 904,
            action: 'approve',
            entity_type: 'risk',
            entity_name: 'UX-24 Activity',
            description: 'Deterministic typography-state fixture.',
            created_at: new Date().toISOString(),
          }],
        }),
      });
    });
    await visit(page, '/?view=risk-committee');
    // Shared `Card` sections render the `glass` surface class (#188: there is no `glass-card`).
    await expect(page.getByText('UX-24 Critical Risk')).toBeVisible();
    const criticalRiskCard = page.locator('main [data-slot="card"]').filter({ hasText: 'UX-24 Critical Risk' });
    await expectReadableTypography(
      criticalRiskCard.getByText('UX-24 Critical Risk'),
      'committee critical-risk title',
    );
    const committeeMetadata = [
      page.getByText('Operations · Claims Processing / FNOL', { exact: true }),
      page.locator('main [data-slot="card"]').filter({ hasText: 'UX-24 Operations' })
        .getByText('2 Risks', { exact: true }),
      // I18N-03: the activity time is a locale-aware relative `<time>` (useFormat), not a fixed "Today".
      page.locator('main [data-slot="card"]').filter({ hasText: 'UX-24 Activity' })
        .locator('time').first(),
    ];
    for (const metadata of committeeMetadata) {
      await expect(metadata).toBeVisible();
      await expectReadableTypography(metadata, 'committee metadata');
    }
    const committeeForegrounds = [
      page.getByRole('heading', { name: 'Critical Risks' }),
      criticalRiskCard.getByText('UX-24 Critical Risk'),
      page.getByRole('heading', { name: 'High-risk Vendors' }),
      page.getByText('UX-24 Critical Vendor', { exact: true }),
      page.getByRole('heading', { name: 'Sum of net Risk scores' }),
      page.getByText('UX-24 Operations', { exact: true }),
      page.getByRole('heading', { name: 'Recent Activity' }),
      page.getByText('UX-24 Activity', { exact: true }),
    ];
    for (const foreground of committeeForegrounds) {
      expect(await foreground.evaluate((element) => getComputedStyle(element).color))
        .toBe(lightForeground);
    }
    expect(await criticalRiskCard.getByText('Deterministic typography-state fixture.', { exact: true })
      .evaluate((element) => getComputedStyle(element).color)).toBe(lightMutedForeground);
    await expectReadableTypography(
      page.locator('main [data-slot="card"]').filter({ hasText: 'UX-24 Activity' }).getByText('Approve', { exact: true }),
      'committee activity action',
    );

    await logout(page);
    await loginAsDemoUser(page, DEMO_ACCOUNTS.ADMIN);
    await visit(page, ADMIN_AUDIT_ROUTE);
    const addUserButton = page.getByRole('button', { name: /Add user|Add from AD/ });
    await expect(addUserButton).toBeVisible();
    const accentFill = await resolveThemeColor(page, 'backgroundColor', 'hsl(var(--accent))');
    const accentHover = await resolveThemeColor(page, 'backgroundColor', 'hsl(var(--accent-hover))');
    const accentForeground = await resolveThemeColor(page, 'color', 'hsl(var(--accent-foreground))');
    expect(await addUserButton.evaluate((element) => getComputedStyle(element).backgroundColor))
      .toBe(accentFill);
    expect(await addUserButton.evaluate((element) => getComputedStyle(element).color))
      .toBe(accentForeground);
    await addUserButton.hover();
    await expect.poll(
      () => addUserButton.evaluate((element) => getComputedStyle(element).backgroundColor),
      { message: 'filled accent action reaches its opaque hover token' },
    ).toBe(accentHover);

    const editAccessButton = page.getByRole('button', { name: /Edit access/i }).first();
    await editAccessButton.click();
    const accessDialog = page.getByRole('dialog', { name: /Edit access settings/i });
    await expect(accessDialog.getByTestId('access-edit-ready')).toBeVisible();
    // Save stays disabled until the access selection changes. The Button primitive fades a
    // disabled control and takes it out of pointer interaction (no hover token; the accent
    // hover is asserted on the enabled Add User action above).
    const accessSaveButton = accessDialog.getByRole('button', { name: 'Save' });
    await expect(accessSaveButton).toBeDisabled();
    expect(await accessSaveButton.evaluate((element) => getComputedStyle(element).opacity)).toBe('0.5');
    expect(await accessSaveButton.evaluate((element) => getComputedStyle(element).backgroundColor))
      .toBe(accentFill);
    await accessDialog.getByRole('button', { name: 'Close' }).click();

    const showPermissionsButton = page.getByRole('button', { name: 'Show all permissions' }).first();
    await expect(showPermissionsButton).toBeVisible();
    await showPermissionsButton.click();
    const permissionAction = page.getByTestId('permission-matrix-action').first();
    await expect(permissionAction).toBeVisible();
    await expectReadableTypography(
      permissionAction,
      'permission action',
    );
    const permissionLabel = permissionAction.locator(':scope > span:not(.sr-only)');
    await expect(permissionLabel).toHaveCount(1);
    await expectReadableTypography(
      permissionLabel,
      'permission description',
    );
    await expect(permissionAction.locator(':scope > .sr-only')).toHaveText('Granted');

    await logout(page);
    await loginAsDemoUser(page, DEMO_ACCOUNTS.CRO);
    await visit(page, '/settings');
    const staticCard = page.locator('main [data-slot="card"]').first();
    const staticBefore = await staticCard.evaluate((element) => {
      const style = getComputedStyle(element);
      return {
        backgroundColor: style.backgroundColor,
        transitionProperty: style.transitionProperty,
        transitionDuration: style.transitionDuration,
      };
    });
    await staticCard.hover();
    const staticAfter = await staticCard.evaluate((element) => getComputedStyle(element).backgroundColor);
    // A static surface never animates: the shared `Card` (#187, #188) transitions no property or
    // has no duration (as the vendor Card above).
    expect(
      staticBefore.transitionProperty === 'none' || staticBefore.transitionDuration.split(',').every((value) => value.trim() === '0s'),
      `static card does not transition (${staticBefore.transitionProperty} ${staticBefore.transitionDuration})`,
    ).toBe(true);
    expect(staticAfter).toBe(staticBefore.backgroundColor);

    await visit(page, '/departments');
    await expectCanonicalInteractiveCardHover(page, page.locator('main button[data-slot="card"]').first(), 'light Department card');

    const vendorRoute = routes.find((route) => route.startsWith('/vendors/'));
    if (!vendorRoute) {
      throw new Error('No vendor detail route was available for the KRI card check');
    }
    const vendorId = Number(vendorRoute.split('/').pop());
    await page.route(`**/api/v1/vendors/${vendorId}`, async (route, request) => {
      if (request.method() !== 'GET') {
        await route.continue();
        return;
      }
      const response = await route.fetch();
      const vendor = await response.json() as Record<string, unknown>;
      vendor.derived = {
        country_category: 'domestic',
        cif: 'yes',
        linked_asset_count: 1,
        linked_process_count: 1,
        cif_process_count: 1,
        h_rank: 4,
        max_criticality: 'critical',
        tier: 'critical',
        cif_chain: 'yes',
        chain_level: 'A',
        direct_sub_provider_names: [],
        direct_sub_provider_count: 0,
        significance_outcome: 'no',
        main_contract_reference: null,
        main_contract_arrangement_type: null,
        main_contract_start_date: null,
        main_contract_end_date: null,
        contract_count: 1,
        main_contract_count: 0,
        is_complete: true,
        inputs: {
          cif_asset_link_count: 1,
          cif_process_link_count: 1,
          tier_cif_chain: true,
          tier_max_rank_at_least_high: true,
          tier_substitutability_match: true,
          cloud_service_link_count: 0,
          manual_process_link_count: 1,
          transitive_process_pair_count: 1,
          missing_for_completeness: [],
        },
        transitive_process_links: [{
          process_id: 9911,
          process_name: 'UX-24 Transitive Process',
          process_cif: 'yes',
          process_criticality: 'critical',
          vendor_id: vendorId,
          vendor_name: String(vendor.name),
          via_asset_id: 9912,
          via_asset_name: 'UX-24 Asset',
        }],
      };
      await route.fulfill({ response, json: vendor });
    });
    await page.route('**/api/v1/vendors/*/contracts?*', async (route, request) => {
      if (request.method() !== 'GET') {
        await route.continue();
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([{
          id: 9913,
          vendor_id: vendorId,
          contract_reference: 'UX-24-ARCHIVED-CONTRACT',
          is_archived: true,
          created_at: '2026-08-20T00:00:00Z',
          updated_at: '2026-08-20T00:00:00Z',
        }]),
      });
    });
    await page.route('**/api/v1/vendors/*/linked-kris', async (route, request) => {
      if (request.method() !== 'GET') {
        await route.continue();
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([{
          id: 9902,
          risk_id: 1,
          metric_name: 'UX-24 Linked KRI',
          description: 'Deterministic card contract fixture.',
          current_value: 4,
          lower_limit: 0,
          upper_limit: 10,
          unit: '%',
          frequency: 'quarterly',
          monitoring_status: 'optimal',
          is_archived: false,
        }]),
      });
    });
    await page.route('**/api/v1/vendors/*/linked-controls', async (route, request) => {
      if (request.method() !== 'GET') {
        await route.continue();
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([{
          id: 9904,
          name: 'UX-24 Linked Control',
          frequency: 'monthly',
          risk_level: 3,
          monitoring_status: 'passed',
          department_name: 'Operations',
          status: 'active',
          is_archived: false,
        }]),
      });
    });
    await page.route('**/api/v1/vendors/*/linked-risks', async (route, request) => {
      if (request.method() !== 'GET') {
        await route.continue();
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([{
          id: 9905,
          risk_id_code: 'UX-24-R',
          name: 'UX-24 Linked Risk',
          process: 'Claims',
          risk_type: 'operational',
          gross_score: 12,
          net_score: 8,
          is_priority: false,
          department_name: 'Operations',
          status: 'active',
          is_archived: false,
        }]),
      });
    });
    await page.route(`**/api/v1/vendors/${vendorId}/sub-outsourcing?*`, async (route, request) => {
      if (request.method() !== 'GET') {
        await route.continue();
        return;
      }
      const derivedBase = {
        contract_reference: 'UX-24-ARCHIVED-CONTRACT',
        contract_vendor_id: vendorId,
        contract_vendor_name: 'UX-24 Vendor',
        critical_service: 'Ano',
        roi_scope: 'Ano',
      };
      const entryBase = {
        vendor_id: vendorId,
        contract_id: 9913,
        predecessor_id: null,
        person_type: 'company',
        identifier_type: 'registration',
        country: 'CZ',
        ict_service_code: 'S17',
        is_archived: false,
        capabilities: null,
        created_at: '2026-08-28T00:00:00Z',
        updated_at: '2026-08-28T00:00:00Z',
      };
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([{
          ...entryBase,
          id: 9915,
          sub_provider_name: 'UX-24 Broken Chain Provider',
          identifier_value: 'UX24-BROKEN',
          derived: {
            ...derivedBase,
            rank: null,
            chain_check: 'CHYBA ŘETĚZCE',
            inputs: {
              contract_id: 9913,
              predecessor_id: null,
              predecessor_rank: null,
              is_direct: true,
              duplicate_key_count: 1,
            },
          },
        }, {
          ...entryBase,
          id: 9916,
          sub_provider_name: 'UX-24 Duplicate Provider',
          identifier_value: 'UX24-DUPLICATE',
          derived: {
            ...derivedBase,
            rank: 2,
            chain_check: 'DUPLICITA',
            inputs: {
              contract_id: 9913,
              predecessor_id: null,
              predecessor_rank: null,
              is_direct: true,
              duplicate_key_count: 2,
            },
          },
        }]),
      });
    });
    await visit(page, vendorRoute);
    const vendorBackButton = page.getByRole('button', { name: 'Back to vendors' });
    await vendorBackButton.hover();
    await expect.poll(
      () => vendorBackButton.evaluate((element) => getComputedStyle(element).color),
      { message: 'Vendor detail Back action reaches the readable hover foreground' },
    ).toBe(lightSecondaryForeground);
    await expect.poll(
      () => readComputedColor(vendorBackButton, 'backgroundColor'),
      { message: 'Vendor detail Back action reaches the secondary hover surface' },
    ).toBe(lightSecondaryHover);
    const accentText = await resolveThemeColor(page, 'color', 'hsl(var(--accent-text))');
    // W9: linked Control / Risk cards are an `article` whose title button stretches over the
    // card (one action, no nested interactive content); the title text is that button.
    const linkedControlTitle = page.getByRole('button', { name: /UX-24 Linked Control/i });
    const linkedControlCard = page.locator('article').filter({ has: linkedControlTitle });
    await expectSemanticFocusRing(page, linkedControlTitle, 'Vendor linked Control card');
    await linkedControlCard.hover();
    await expect.poll(
      () => linkedControlTitle.evaluate((element) => getComputedStyle(element).color),
      { message: 'linked Control title reaches the readable hover foreground' },
    ).toBe(accentText);
    expect(await readComputedColor(linkedControlCard.locator('svg rect').nth(1), 'color')).toBe(successGaugeZone);
    // #185: the risk code is its own element and the card action's description, not part of its name.
    const linkedRiskTitle = page.getByRole('button', { name: 'UX-24 Linked Risk', exact: true });
    const linkedRiskCard = page.locator('article').filter({ has: linkedRiskTitle });
    await expect(linkedRiskTitle).toHaveAccessibleDescription('UX-24-R');
    await expectSemanticFocusRing(page, linkedRiskTitle, 'Vendor linked Risk card');
    await linkedRiskCard.hover();
    await expect.poll(
      () => linkedRiskTitle.evaluate((element) => getComputedStyle(element).color),
      { message: 'linked Risk title reaches the readable hover foreground' },
    ).toBe(accentText);
    const linkedKriTitle = page.getByRole('button', { name: 'UX-24 Linked KRI' });
    const linkedKriCard = page.getByRole('article').filter({ has: linkedKriTitle });
    expect(await readComputedColor(linkedKriCard.locator('svg rect').nth(1), 'color')).toBe(successGaugeZone);
    await expectReadableTypography(linkedKriCard.getByText('Metric Detail'), 'KRI gauge descriptor');
    await expectReadableTypography(linkedKriCard.getByText(/min$/), 'KRI gauge minimum');
    await expectReadableTypography(linkedKriCard.getByText(/max$/), 'KRI gauge maximum');
    for (const heading of await page.getByTestId('vendor-derived-transitive').locator('thead th').all()) {
      await expectReadableTypography(heading, 'Vendor derived table heading');
    }
    await expectReadableTypography(
      page.getByTestId('vendor-contracts-archived').getByRole('heading'),
      'Archived-contract heading',
    );
    await expectReadableTypography(
      page.getByTestId('vendor-sub-outsourcing-chain-error-9915'),
      'Sub-outsourcing chain-error status',
    );
    await expectReadableTypography(
      page.getByText('Duplicate', { exact: true }),
      'Sub-outsourcing duplicate status',
    );
    for (const criticalStatus of await page.getByText('Critical service', { exact: true }).all()) {
      await expectReadableTypography(criticalStatus, 'Sub-outsourcing critical-service status');
    }
    const kriCardBefore = await linkedKriCard.evaluate((element) => {
      const style = getComputedStyle(element);
      return { backgroundColor: style.backgroundColor, transitionProperty: style.transitionProperty };
    });
    expect(kriCardBefore.transitionProperty).not.toContain('all');
    await linkedKriCard.hover();
    await expect.poll(
      () => linkedKriCard.evaluate((element) => getComputedStyle(element).backgroundColor),
      { message: 'KRI action card reaches its named hover surface' },
    ).not.toBe(kriCardBefore.backgroundColor);

    await page.route('**/api/v1/vendors?*', async (route, request) => {
      if (request.method() !== 'GET') {
        await route.continue();
        return;
      }
      const response = await route.fetch();
      const payload = await response.json() as { items?: Array<Record<string, unknown>> };
      if (payload.items?.[0]) {
        payload.items[0] = {
          ...payload.items[0],
          is_archived: true,
          capabilities: {
            ...(payload.items[0].capabilities as Record<string, unknown> | undefined),
            can_restore: true,
          },
        };
      }
      await route.fulfill({ response, json: payload });
    });
    await visit(page, '/vendors');
    const vendorRow = page.locator('main tbody tr').first();
    await expectReadableTypography(
      vendorRow.locator('td').nth(0).locator('span').nth(1),
      'Vendor process metadata',
    );
    await expectReadableTypography(
      vendorRow.locator('td').nth(2).locator('span.flex.flex-col > span').last(),
      'Vendor owner metadata',
    );
    await expectReadableTypography(
      vendorRow.getByText('Inactive', { exact: true }),
      'Vendor status',
    );
    // PG-28: archived register rows use the shared RowRestoreButton ("Restore {name}").
    await expectReadableTypography(
      vendorRow.getByRole('button', { name: /^Restore\b/ }),
      'Vendor Restore action',
    );

    await visit(page, '/processes');
    await page.getByRole('button', { name: 'By Department' }).click();
    const registerGroupCard = page.getByTestId('register-group-card').first();
    await expect(registerGroupCard).toBeVisible();
    expect(await registerGroupCard.getByRole('heading')
      .evaluate((element) => getComputedStyle(element).color)).toBe(lightForeground);
    expect(await registerGroupCard.locator('p').first()
      .evaluate((element) => getComputedStyle(element).color)).toBe(lightForeground);
    const registerCardBefore = await registerGroupCard.evaluate((element) => ({
      backgroundColor: getComputedStyle(element).backgroundColor,
      transitionProperty: getComputedStyle(element).transitionProperty,
    }));
    expect(registerCardBefore.transitionProperty).not.toContain('all');
    await registerGroupCard.hover();
    await expect.poll(
      () => registerGroupCard.evaluate((element) => getComputedStyle(element).backgroundColor),
      { message: 'register action card reaches its named hover surface' },
    ).not.toBe(registerCardBefore.backgroundColor);
    await registerGroupCard.click();
    const registerBackButton = page.getByRole('button', { name: /Back/i });
    await expect(registerBackButton).toBeVisible();
    expect(await registerBackButton.evaluate((element) => getComputedStyle(element).color))
      .toBe(lightMutedForeground);
    await registerBackButton.hover();
    await expect.poll(
      () => registerBackButton.evaluate((element) => getComputedStyle(element).color),
      { message: 'selected register Back action reaches the readable hover foreground' },
    ).toBe(lightForeground);
    expect(await registerBackButton.locator('..').getByRole('heading')
      .evaluate((element) => getComputedStyle(element).color)).toBe(lightForeground);

    await page.route('**/api/v1/orphaned-items/overview*', async (route, request) => {
      if (request.method() !== 'GET') {
        await route.continue();
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          stats: {
            risk_count: 1,
            control_count: 0,
            kri_count: 0,
            threat_count: 0,
            process_count: 0,
            asset_count: 0,
            vendor_count: 1,
            total_count: 2,
          },
          items: [{
            id: 9910,
            item_type: 'risk',
            item_id: 9910,
            item_name: 'UX-24 Orphaned Risk',
            item_description: 'Deterministic Governance readability fixture.',
            item_identifier: 'UX-24-ORPHAN',
            department_name: 'Operations',
            previous_owner_name: 'Former Owner',
            previous_owner_email: 'former.owner@example.test',
            orphaned_at: '2026-08-20T00:00:00Z',
            status: 'pending',
            request_reason_required: false,
            capabilities: {
              can_resolve: true,
              can_view_detail: true,
              requires_department: false,
              requires_owner: true,
              requires_risk: false,
            },
          }, {
            id: 9914,
            item_type: 'vendor',
            item_id: 9914,
            responsibility_role: 'outsourcing_owner',
            item_name: 'UX-24 Orphaned Vendor',
            item_description: 'Deterministic uncategorised responsibility fixture.',
            item_identifier: 'UX-24-VENDOR-ORPHAN',
            department_name: 'Uncategorised',
            previous_owner_name: 'Vendor Former Owner',
            previous_owner_email: 'vendor.former@example.test',
            orphaned_at: '2026-08-20T00:00:00Z',
            status: 'pending',
            request_reason_required: false,
            capabilities: {
              can_resolve: false,
              can_view_detail: false,
              requires_department: true,
              requires_owner: true,
              requires_risk: false,
            },
          }],
          last_scan_at: '2026-08-28T00:00:00Z',
          scan_status: 'succeeded',
        }),
      });
    });
    await visit(page, '/governance');
    const governanceHeading = page.getByRole('heading', { name: 'Governance Oversight' });
    expect(await governanceHeading.evaluate((element) => getComputedStyle(element).color))
      .toBe(lightForeground);
    const governanceActionCard = page.getByTestId('governance-filter-card-risk');
    const governanceStaticCard = page.getByTestId('governance-filter-card-total');
    await expect(governanceActionCard).toBeVisible();
    await expect(governanceStaticCard).toBeVisible();
    expect(await governanceActionCard.getByText('Pending Orphans', { exact: true })
      .evaluate((element) => getComputedStyle(element).color)).toBe(lightMutedForeground);
    // The filter card is one button (Card as="button", §4.10), so its count is phrasing text,
    // not a heading; the count is the card's last text line.
    expect(await governanceActionCard.locator('p').last()
      .evaluate((element) => getComputedStyle(element).color)).toBe(lightForeground);
    const governanceCardLabels = [
      ['risk', 'Risks', 'Action Required'],
      ['control', 'Controls', 'No action needed'],
      ['kri', 'KRIs', 'No action needed'],
      ['threat', 'Threats', 'No action needed'],
      ['process', 'Processes', 'No action needed'],
      ['asset', 'Assets', 'No action needed'],
      ['vendor', 'Vendors', 'Action Required'],
      ['total', 'Total', 'Grand Total'],
    ] as const;
    for (const [id, subtitle, trend] of governanceCardLabels) {
      const card = page.getByTestId(`governance-filter-card-${id}`);
      await expectReadableTypography(card.getByText(subtitle, { exact: true }), `${subtitle} card subtitle`);
      await expectReadableTypography(card.getByText(trend, { exact: true }), `${subtitle} card trend`);
    }
    await expectReadableTypography(
      page.getByText('Orphaned Risks', { exact: true }),
      'Governance Orphaned Risks section label',
    );
    const orphanedTable = page.getByTestId('governance-orphaned-table');
    expect(await orphanedTable.getByRole('heading', { name: 'Orphaned Items (1)' })
      .evaluate((element) => getComputedStyle(element).color)).toBe(lightForeground);
    for (const text of [
      'Risk',
      'UX-24 Orphaned Risk',
      'Former Owner',
    ]) {
      expect(await orphanedTable.getByText(text, { exact: true })
        .evaluate((element) => getComputedStyle(element).color)).toBe(lightForeground);
    }
    const governanceRiskStateAxe = await new AxeBuilder({ page })
      .include('[data-testid="governance-orphaned-table"]')
      .withRules(['color-contrast'])
      .analyze();
    expect(
      governanceRiskStateAxe.violations,
      JSON.stringify(governanceRiskStateAxe.violations, null, 2),
    ).toEqual([]);
    await page.getByTestId('governance-filter-card-vendor').click();
    await expect(orphanedTable.getByText('UX-24 Orphaned Vendor', { exact: true })).toBeVisible();
    for (const text of ['Vendor', 'UX-24 Orphaned Vendor', 'Vendor Former Owner']) {
      expect(await orphanedTable.getByText(text, { exact: true })
        .evaluate((element) => getComputedStyle(element).color)).toBe(lightForeground);
    }
    const responsibility = orphanedTable.getByText('Outsourcing Owner responsibility', { exact: true });
    const uncategorised = orphanedTable.getByText('Uncategorised', { exact: true });
    await expectReadableTypography(responsibility, 'Governance responsibility metadata');
    await expectReadableTypography(uncategorised, 'Governance uncategorised metadata');
    expect(await responsibility.evaluate((element) => getComputedStyle(element).color))
      .toBe(lightMutedForeground);
    // The uncategorised marker is a soft warning Badge (§4.9): warning text on the 10% warning tint.
    expect(await uncategorised.evaluate((element) => getComputedStyle(element).color))
      .toBe(lightWarningText);
    expect(await readComputedColor(uncategorised, 'backgroundColor'))
      .toBe(await page.evaluate(normalizeComputedColor,
        await resolveThemeColor(page, 'backgroundColor', 'hsl(var(--warning) / 0.1)')));
    const vendorOrphanRow = orphanedTable.getByRole('row').filter({ hasText: 'UX-24 Orphaned Vendor' });
    await vendorOrphanRow.hover();
    await expect.poll(
      () => vendorOrphanRow.getByText('UX-24 Orphaned Vendor', { exact: true })
        .evaluate((element) => getComputedStyle(element).color),
      { message: 'orphaned item title reaches the readable hover foreground' },
    ).toBe(lightAccentText);
    const governanceVendorStateAxe = await new AxeBuilder({ page })
      .include('[data-testid="governance-orphaned-table"]')
      .withRules(['color-contrast'])
      .analyze();
    expect(
      governanceVendorStateAxe.violations,
      JSON.stringify(governanceVendorStateAxe.violations, null, 2),
    ).toEqual([]);
    await governanceActionCard.click();
    await expect(orphanedTable.getByText('UX-24 Orphaned Risk', { exact: true })).toBeVisible();
    const orphanOwnerEmail = page.locator('main tbody tr').first().locator('td').nth(4).locator('p').last();
    await expectReadableTypography(orphanOwnerEmail, 'Governance orphan owner email');
    const governanceActionBefore = await governanceActionCard.evaluate((element) => getComputedStyle(element).backgroundColor);
    const governanceStaticBefore = await governanceStaticCard.evaluate((element) => ({
      backgroundColor: getComputedStyle(element).backgroundColor,
      transitionProperty: getComputedStyle(element).transitionProperty,
      transitionDuration: getComputedStyle(element).transitionDuration,
    }));
    await governanceActionCard.hover();
    await expect.poll(
      () => governanceActionCard.evaluate((element) => getComputedStyle(element).backgroundColor),
      { message: 'governance action card reaches its hover surface' },
    ).not.toBe(governanceActionBefore);
    await governanceStaticCard.hover();
    expect(await governanceStaticCard.evaluate((element) => getComputedStyle(element).backgroundColor))
      .toBe(governanceStaticBefore.backgroundColor);
    // A static Card (#188: no `.glass-card` and its `transition-property: none`) transitions nothing:
    // no transitioned property or no duration, as the Settings static card below.
    expect(
      governanceStaticBefore.transitionProperty === 'none'
        || governanceStaticBefore.transitionDuration.split(',').every((value) => value.trim() === '0s'),
      `governance static card does not transition (${governanceStaticBefore.transitionProperty} ${governanceStaticBefore.transitionDuration})`,
    ).toBe(true);

    const resolveButton = page.getByRole('button', { name: /Resolve/i }).first();
    await resolveButton.click();
    const resolveDialog = page.getByRole('dialog');
    await expect(resolveDialog).toBeVisible();
    const resolveSubmitButton = resolveDialog.getByRole('button', { name: /Resolve item|Link risk|Submit for Approval/i });
    // The fixture orphan has no owner candidates for this user, so the primary action stays
    // disabled until an owner is chosen: the Button primitive fades it on the accent fill (the
    // accent hover is asserted on the enabled Vendor Create action below).
    await expect(resolveSubmitButton).toBeDisabled();
    expect(await resolveSubmitButton.evaluate((element) => getComputedStyle(element).opacity)).toBe('0.5');
    expect(await resolveSubmitButton.evaluate((element) => getComputedStyle(element).backgroundColor))
      .toBe(accentFill);
    await resolveDialog.getByRole('button', { name: 'Close' }).click();

    await visit(page, '/vendors/new');
    const vendorPrimaryButton = page.getByRole('button', { name: 'Create' });
    await vendorPrimaryButton.hover();
    await expect.poll(
      () => vendorPrimaryButton.evaluate((element) => getComputedStyle(element).backgroundColor),
      { message: 'Vendor primary action reaches the opaque accent hover token' },
    ).toBe(accentHover);

    await page.emulateMedia({ reducedMotion: 'reduce' });
    await visit(page, '/departments');
    await expect.poll(async () => page.evaluate(() => (
      document.getAnimations().filter((animation) => animation.playState === 'running').length
    )), { message: 'reduced-motion leaves no running animations' }).toBe(0);
  });
});
