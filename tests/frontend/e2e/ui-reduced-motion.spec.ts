import type { Page } from '@playwright/test';

import { expect, test } from './fixtures/auth.fixture';
import { E2E_RISKS } from './fixtures/e2e-data';
import { getKRIByMetricName, getRiskByCode } from './helpers/api-auth';
import { withPresentation } from './helpers/presentation';

/**
 * #191 (UIC-17, c8): reduced motion is honoured by CSS and Framer consumers, measured from what the
 * browser renders, frame by frame, under `prefers-reduced-motion: reduce` and with no preference.
 *
 *  - CSS: every computed transition / animation is removed (duration 0, animation `none`), and a
 *    loading spinner stands still while its `role="status"` label still says what is loading.
 *  - Framer: an entrance transform (Risk detail overview cards), the Dashboard filter disclosure
 *    (height) and a dialog (backdrop opacity + surface scale) are at their final values from the
 *    first rendered frame, and focus still moves into the dialog.
 *  - Migrated consumers (Dashboard, KRI detail overview) render in place in both modes.
 *
 * The no-preference runs are the control: they show each probe does see the motion it removes.
 */

type Motion = 'reduce' | 'no-preference';
const MODES: Motion[] = ['reduce', 'no-preference'];

/** Samples, per animation frame from document start, the elements that are mid-transform/fade. */
async function recordFrames(page: Page): Promise<void> {
    await page.addInitScript(() => {
        const samples: Array<{ moving: number }> = [];
        (window as unknown as { __motionFrames: typeof samples }).__motionFrames = samples;
        const isIdentity = (transform: string) => (
            transform === 'none'
            || /^matrix\(1, 0, 0, 1, 0, 0\)$/.test(transform)
        );
        const tick = () => {
            let moving = 0;
            for (const element of Array.from(document.querySelectorAll<HTMLElement>('#main-content [style*="transform"], #main-content [style*="opacity"]'))) {
                const style = getComputedStyle(element);
                if (!isIdentity(style.transform) || Number(style.opacity) < 1) moving += 1;
            }
            samples.push({ moving });
            requestAnimationFrame(tick);
        };
        requestAnimationFrame(tick);
    });
}

async function framesWithMotion(page: Page): Promise<number> {
    return page.evaluate(() => (window as unknown as { __motionFrames: Array<{ moving: number }> })
        .__motionFrames.filter((sample) => sample.moving > 0).length);
}

/** The longest computed transition / animation anywhere in the document, in ms. */
async function longestCssMotion(page: Page) {
    return page.evaluate(() => {
        const ms = (value: string) => Math.max(0, ...value.split(',').map((part) => {
            const text = part.trim();
            return text.endsWith('ms') ? Number.parseFloat(text) : Number.parseFloat(text) * 1000;
        }));
        let transition = 0;
        let animated = 0;
        for (const element of Array.from(document.querySelectorAll('*'))) {
            const style = getComputedStyle(element);
            transition = Math.max(transition, ms(style.transitionDuration));
            if (style.animationName !== 'none' && ms(style.animationDuration) > 0) animated += 1;
        }
        return { transition, animated };
    });
}

async function openAs(page: Page, path: string, motion: Motion): Promise<void> {
    await page.emulateMedia({ reducedMotion: motion });
    await page.setViewportSize({ width: 1440, height: 900 });
    await withPresentation(page, { theme: 'riskhub', locale: 'en' });
    await page.goto(path);
    await expect(page.locator('#main-content h1').first()).toBeVisible({ timeout: 20_000 });
}

test.describe('Reduced motion (#191)', { tag: '@ui-motion' }, () => {
    for (const motion of MODES) {
        const reduced = motion === 'reduce';

        test(`Dashboard CSS motion, spinner and filter disclosure: ${motion}`, async ({ croPage: page }) => {
            test.setTimeout(90_000);
            let releaseBreaches: () => void = () => undefined;
            const held = new Promise<void>((resolve) => { releaseBreaches = resolve; });
            await page.route('**/api/v1/kris/breaches*', async (route) => {
                if (route.request().method() === 'GET') await held;
                await route.fallback();
            });
            await recordFrames(page);
            await openAs(page, '/', motion);

            // A CSS spinner: still under reduced motion, spinning otherwise; its label stays truthful.
            const widget = page.getByTestId('dashboard-kri-breach-widget');
            const status = widget.getByRole('status');
            await expect(status).toHaveText('Loading Active Breaches…');
            const spinner = widget.locator('.animate-spin');
            const running = await spinner.evaluate((element) => element.getAnimations().length);
            expect(running, 'running spinner animations').toBe(reduced ? 0 : 1);
            const css = await longestCssMotion(page);
            if (reduced) {
                expect(css).toEqual({ transition: 0, animated: 0 });
            } else {
                expect(css.transition).toBeGreaterThan(0);
                expect(css.animated).toBeGreaterThan(0);
            }
            releaseBreaches();
            await expect(status).toHaveCount(0, { timeout: 15_000 });

            // Dashboard sections render in place (no entrance) in both modes.
            await expect(page.getByTestId('dashboard-gross-risk-matrix-card')).toBeVisible();
            expect(await framesWithMotion(page), 'Dashboard frames with an entrance in flight').toBe(0);

            // Framer disclosure (height): final height on the first frame only under reduced motion.
            const toggle = page.locator('button[aria-controls][aria-expanded="false"]').filter({ hasText: 'Filters' });
            const heights = await toggle.evaluate(async (button) => {
                const panelId = button.getAttribute('aria-controls');
                (button as HTMLButtonElement).click();
                const frames: number[] = [];
                for (let index = 0; index < 20; index += 1) {
                    await new Promise((resolve) => requestAnimationFrame(resolve));
                    frames.push(document.getElementById(panelId ?? '')?.getBoundingClientRect().height ?? -1);
                }
                await new Promise((resolve) => setTimeout(resolve, 500));
                return { frames, final: document.getElementById(panelId ?? '')?.getBoundingClientRect().height ?? -1 };
            });
            expect(heights.final).toBeGreaterThan(0);
            const partial = heights.frames.filter((height) => height >= 0 && Math.abs(height - heights.final) > 1);
            if (reduced) expect(partial, 'disclosure frames below the final height').toEqual([]);
            else expect(partial.length, 'disclosure frames below the final height').toBeGreaterThan(0);
        });

        test(`Dialog open lands at its final pose and takes focus: ${motion}`, async ({ croPage: page }) => {
            test.setTimeout(90_000);
            await openAs(page, '/', motion);
            const cell = page.getByTestId('dashboard-gross-risk-matrix-card').getByRole('button').first();
            await expect(cell).toBeVisible({ timeout: 20_000 });
            const frames = await cell.evaluate(async (element) => {
                (element as HTMLButtonElement).click();
                const samples: Array<{ backdrop: number; transform: string } | null> = [];
                for (let index = 0; index < 12; index += 1) {
                    await new Promise((resolve) => requestAnimationFrame(resolve));
                    const backdrop = document.querySelector<HTMLElement>('[data-dialog-backdrop="true"]');
                    const dialog = document.querySelector<HTMLElement>('[role="dialog"], [role="alertdialog"]');
                    samples.push(backdrop && dialog ? {
                        backdrop: Number(getComputedStyle(backdrop).opacity),
                        transform: getComputedStyle(dialog).transform,
                    } : null);
                }
                return samples.filter((sample): sample is { backdrop: number; transform: string } => sample !== null);
            });
            expect(frames.length).toBeGreaterThan(0);
            const inFlight = frames.filter((frame) => frame.backdrop < 1 || !/^(none|matrix\(1, 0, 0, 1, 0, 0\))$/.test(frame.transform));
            if (reduced) expect(inFlight, 'dialog frames short of the final pose').toEqual([]);
            else expect(inFlight.length, 'dialog frames short of the final pose').toBeGreaterThan(0);

            const dialog = page.getByRole('dialog');
            await expect(dialog).toBeVisible();
            await expect.poll(() => dialog.evaluate((element) => element.contains(document.activeElement))).toBe(true);
        });

        test(`Detail overviews: Framer entrance removed, migrated KRI overview in place: ${motion}`, async ({ croPage: page }) => {
            test.setTimeout(90_000);
            const [risk, kri] = await Promise.all([
                getRiskByCode(E2E_RISKS.PRIORITY_PRIVILEGED_APPROVAL.code),
                getKRIByMetricName('E2E-KRI-004 Fraud Detection Rate'),
            ]);
            expect(risk?.id && kri?.id, 'fixtures').toBeTruthy();
            await recordFrames(page);

            // Risk overview summary cards still enter with a Framer y-offset; reduced motion removes it.
            await openAs(page, `/risks/${risk!.id}`, motion);
            await expect(page.locator('#main-content .glass-card, #main-content .glass').first()).toBeVisible();
            await expect.poll(() => framesWithMotion(page).then((count) => count > 0 || reduced)).toBe(true);
            const riskFrames = await framesWithMotion(page);
            if (reduced) expect(riskFrames, 'Risk overview frames with an entrance in flight').toBeLessThanOrEqual(1);
            else expect(riskFrames, 'Risk overview frames with an entrance in flight').toBeGreaterThan(1);

            // The migrated KRI overview has no entrance in either mode.
            await openAs(page, `/kris/${kri!.id}`, motion);
            await expect(page.getByTestId('kri-linked-risk-section')).toBeVisible();
            expect(await framesWithMotion(page), 'KRI overview frames with an entrance in flight').toBe(0);
            if (reduced) expect(await longestCssMotion(page)).toEqual({ transition: 0, animated: 0 });
        });
    }
});
