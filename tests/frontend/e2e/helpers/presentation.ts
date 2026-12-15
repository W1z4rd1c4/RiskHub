import type { Page } from '@playwright/test';
import { expect } from '@playwright/test';

/**
 * Shared theme / locale seeding for E2E specs (#182 verification matrix).
 *
 * The app reads the persisted presentation from `localStorage` before the first paint and then
 * hydrates it from `GET /api/v1/preferences`, so both must agree or the server copy wins and the
 * page flips mid-test. `withPresentation` seeds both; `expectPresentation` proves the rendered
 * document took them (`html.theme-*` class and `lang`).
 */
export const THEMES = ['riskhub', 'light', 'dark'] as const;
export const LOCALES = ['en', 'cs'] as const;

export type Theme = (typeof THEMES)[number];
export type Locale = (typeof LOCALES)[number];
export interface Presentation {
    theme: Theme;
    locale: Locale;
}

export const THEME_STORAGE_KEY = 'riskhub-theme';
export const LOCALE_STORAGE_KEY = 'riskhub-language';

const PREFERENCES_ROUTE = '**/api/v1/preferences';

/** Seeds `localStorage` for every document the page loads from now on. */
async function seedStorage(page: Page, presentation: Partial<Presentation>): Promise<void> {
    await page.addInitScript(({ theme, locale, themeKey, localeKey }) => {
        if (theme) localStorage.setItem(themeKey, theme);
        if (locale) localStorage.setItem(localeKey, locale);
    }, { ...presentation, themeKey: THEME_STORAGE_KEY, localeKey: LOCALE_STORAGE_KEY });
}

/**
 * Applies a theme and locale to every subsequent navigation: seeds `localStorage` and answers the
 * preferences GET with the same values (writes still reach the backend). Calling it again replaces
 * the previous preferences stub; the latest init script wins because it runs last.
 */
export async function withPresentation(page: Page, presentation: Presentation): Promise<void> {
    await page.unroute(PREFERENCES_ROUTE);
    await page.route(PREFERENCES_ROUTE, async (route, request) => {
        if (request.method() !== 'GET') {
            await route.continue();
            return;
        }
        await route.fulfill({ json: { theme: presentation.theme, language: presentation.locale } });
    });
    await seedStorage(page, presentation);
}

export async function setTheme(page: Page, theme: Theme, locale: Locale = 'en'): Promise<void> {
    await withPresentation(page, { theme, locale });
}

export async function setLocale(page: Page, locale: Locale, theme: Theme = 'riskhub'): Promise<void> {
    await withPresentation(page, { theme, locale });
}

export async function expectLocale(page: Page, locale: Locale): Promise<void> {
    const language = { en: /^en(?:-|$)/, cs: /^cs(?:-|$)/ };
    await expect(page.locator('html')).toHaveAttribute('lang', language[locale]);
}

/** Asserts the loaded document renders the requested theme class and language. */
export async function expectPresentation(page: Page, { theme, locale }: Presentation): Promise<void> {
    await expect(page.locator('html')).toContainClass(`theme-${theme}`);
    await expectLocale(page, locale);
}
