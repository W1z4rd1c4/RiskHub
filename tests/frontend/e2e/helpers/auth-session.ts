/**
 * Reusable browser session seeding and storageState helpers for Playwright E2E tests.
 *
 * RiskHub keeps JWT access tokens in JS memory and persists browser sessions via
 * HttpOnly refresh cookies (`riskhub_refresh_token`), a JS-readable hint cookie
 * (`riskhub_refresh_hint=1`), and an HttpOnly CSRF cookie (`riskhub_csrf_token`).
 *
 * IMPORTANT: `POST /api/v1/auth/refresh` performs single-use refresh token rotation
 * (revoking the consumed `jti`). Therefore:
 * - Prefer `seedAuthenticatedContext` / `seedAuthenticatedPage` / `createAuthenticatedStorageState`
 *   for independent contexts: each `POST /api/v1/auth/demo-login` mints an isolated
 *   refresh token chain via API (~15ms, no `/login` UI render/click overhead) and never
 *   collides across concurrent contexts or tests that log out / mutate preferences.
 * - Use `ensureAuthenticatedStorageState` ONLY in strictly sequential read-only flows
 *   where a single context holds the lease at a time and calls `updateCachedStorageState`
 *   before closing (or `clearAuthenticatedStorageStateCache` on logout/failure).
 */
import { request, type APIRequestContext, type BrowserContext, type Page } from '@playwright/test';

import { getDemoTokenOptionsByAccountName, type DemoTokenOptions } from './api-auth';
import { loginAsDemoUser } from './login';
import { waitForPreferencesHydration } from './waitForPreferencesHydration';

const DEFAULT_FRONTEND_BASE_URL = 'http://localhost:5173';

export type AuthenticatedStorageState = Awaited<ReturnType<BrowserContext['storageState']>>;

export interface SeedSessionOptions {
    baseURL?: string;
    timeout?: number;
}

export interface SeedPageOptions extends SeedSessionOptions {
    targetPath?: string;
    fallbackToUiLogin?: boolean;
}

export interface StorageStateOptions extends SeedSessionOptions {
    forceRefresh?: boolean;
}

export interface SeededSessionResult {
    email: string;
    accessToken: string;
    postLoginPath: string;
}

interface DemoLoginResponseBody {
    access_token?: unknown;
    post_login_redirect_to?: unknown;
    user?: {
        role?: unknown;
        me_capabilities?: {
            can_view_admin_console?: unknown;
        } | null;
    } | null;
}

const cachedStorageStates = new Map<string, AuthenticatedStorageState>();

function resolveFrontendBaseUrl(baseURL?: string): string {
    return baseURL || process.env.FRONTEND_URL || DEFAULT_FRONTEND_BASE_URL;
}

function buildStorageStateCacheKey(baseURL: string, email: string): string {
    return `${baseURL.replace(/\/+$/, '')}::${email.trim().toLowerCase()}`;
}

function resolvePostLoginPath(payload: DemoLoginResponseBody): string {
    const redirect = payload.post_login_redirect_to;
    if (typeof redirect === 'string' && redirect.startsWith('/') && !redirect.startsWith('//')) {
        return redirect;
    }
    if (
        payload.user?.me_capabilities?.can_view_admin_console === true
        || payload.user?.role === 'admin'
    ) {
        return '/admin';
    }
    return '/';
}

async function seedDemoSessionViaRequestContext(
    apiContext: APIRequestContext,
    tokenOptions: DemoTokenOptions,
    baseURL: string,
    timeout: number,
): Promise<SeededSessionResult> {
    const { email, fallbackUserIds = [] } = tokenOptions;
    const candidates: Array<{ path: string; data?: Record<string, string> }> = [
        { path: '/api/v1/auth/demo-login', data: { email } },
        ...fallbackUserIds.map((id) => ({ path: `/api/v1/auth/demo-login/${id}` })),
    ];

    for (const candidate of candidates) {
        const url = new URL(candidate.path, baseURL).toString();
        const response = await apiContext.post(url, {
            data: candidate.data ?? {},
            headers: { 'Content-Type': 'application/json' },
            timeout,
        });
        if (!response.ok()) {
            continue;
        }
        const payload = await response.json() as DemoLoginResponseBody;
        if (typeof payload.access_token === 'string' && payload.access_token.length > 0) {
            return {
                email,
                accessToken: payload.access_token,
                postLoginPath: resolvePostLoginPath(payload),
            };
        }
    }

    throw new Error(`Failed to seed authenticated browser session for ${email} via ${baseURL}`);
}

/**
 * Seed fresh, rotation-safe authentication cookies (`riskhub_refresh_token`,
 * `riskhub_refresh_hint`, `riskhub_csrf_token`) directly into `context` via API
 * without loading `/login` or clicking the demo account picker.
 */
export async function seedAuthenticatedContext(
    context: BrowserContext,
    accountName: string,
    options: SeedSessionOptions = {},
): Promise<SeededSessionResult> {
    const baseURL = resolveFrontendBaseUrl(options.baseURL);
    const timeout = options.timeout ?? 15_000;
    const tokenOptions = getDemoTokenOptionsByAccountName(accountName);
    return seedDemoSessionViaRequestContext(context.request, tokenOptions, baseURL, timeout);
}

/**
 * Seed cookies on `page.context()`, navigate straight to `targetPath` (or the role's
 * landing page), and wait for authenticated app hydration. Skips `/login` rendering
 * and demo-picker clicks while preserving full CSRF/refresh bootstrap fidelity.
 */
export async function seedAuthenticatedPage(
    page: Page,
    accountName: string,
    options: SeedPageOptions = {},
): Promise<SeededSessionResult> {
    const baseURL = resolveFrontendBaseUrl(options.baseURL);
    const timeout = options.timeout ?? 15_000;
    const hydrationTimeout = timeout + 5_000;
    const fallbackToUiLogin = options.fallbackToUiLogin ?? true;

    try {
        const seeded = await seedAuthenticatedContext(page.context(), accountName, {
            ...options,
            baseURL,
        });
        const targetPath = options.targetPath ?? seeded.postLoginPath;
        await page.goto(new URL(targetPath, baseURL).toString(), { waitUntil: 'domcontentloaded' });

        // Race authenticated shell appearance against an early /login redirect so a
        // failed silent refresh falls back immediately instead of hanging for the full
        // preferences hydration timeout.
        const bootstrapHandle = await page.waitForFunction(
            () => {
                if (window.location.pathname === '/login') {
                    return 'login';
                }
                if (document.querySelector('nav, [data-testid="logout-button"]')) {
                    return 'hydrated';
                }
                return false;
            },
            undefined,
            { timeout: hydrationTimeout },
        );
        let bootstrapOutcome: 'login' | 'hydrated' | false;
        try {
            bootstrapOutcome = await bootstrapHandle.jsonValue();
        } finally {
            await bootstrapHandle.dispose();
        }

        const pathname = new URL(page.url()).pathname;
        if (bootstrapOutcome === 'login' || pathname === '/login') {
            throw new Error(`Seeded session for '${accountName}' redirected back to /login`);
        }

        await waitForPreferencesHydration(page, hydrationTimeout);
        return seeded;
    } catch (error) {
        if (!fallbackToUiLogin) {
            throw error;
        }
        await loginAsDemoUser(page, accountName, { timeout, baseURL });
        if (options.targetPath) {
            const currentUrl = new URL(page.url());
            const targetUrl = new URL(options.targetPath, baseURL);
            if (currentUrl.href !== targetUrl.href) {
                await page.goto(targetUrl.toString(), { waitUntil: 'domcontentloaded' });
                await waitForPreferencesHydration(page, hydrationTimeout);
            }
        }
        const tokenOptions = getDemoTokenOptionsByAccountName(accountName);
        return {
            email: tokenOptions.email,
            accessToken: '',
            postLoginPath: new URL(page.url()).pathname,
        };
    }
}

/**
 * Mint a fresh, unrotated Playwright `storageState` via API without launching a browser page.
 * Safe to pass directly into `browser.newContext({ storageState })` even across concurrent contexts.
 */
export async function createAuthenticatedStorageState(
    accountName: string,
    options: SeedSessionOptions = {},
): Promise<AuthenticatedStorageState> {
    const baseURL = resolveFrontendBaseUrl(options.baseURL);
    const timeout = options.timeout ?? 15_000;
    const tokenOptions = getDemoTokenOptionsByAccountName(accountName);

    const apiContext = await request.newContext({ baseURL });
    try {
        await seedDemoSessionViaRequestContext(apiContext, tokenOptions, baseURL, timeout);
        return await apiContext.storageState();
    } finally {
        await apiContext.dispose();
    }
}

/**
 * Per-worker cached `storageState` helper for strictly sequential read-only specs.
 * Call `updateCachedStorageState(accountName, context)` before closing the context
 * so the rotated HttpOnly refresh cookie is persisted for the next sequential consumer.
 */
export async function ensureAuthenticatedStorageState(
    accountName: string,
    options: StorageStateOptions = {},
): Promise<AuthenticatedStorageState> {
    const baseURL = resolveFrontendBaseUrl(options.baseURL);
    const tokenOptions = getDemoTokenOptionsByAccountName(accountName);
    const cacheKey = buildStorageStateCacheKey(baseURL, tokenOptions.email);

    if (!options.forceRefresh) {
        const cached = cachedStorageStates.get(cacheKey);
        if (cached) {
            return cached;
        }
    }

    const state = await createAuthenticatedStorageState(accountName, options);
    cachedStorageStates.set(cacheKey, state);
    return state;
}

/**
 * Persist a context's rotated cookie jar back into the per-worker `storageState` cache.
 */
export async function updateCachedStorageState(
    accountName: string,
    context: BrowserContext,
    baseURL?: string,
): Promise<void> {
    const resolvedBaseUrl = resolveFrontendBaseUrl(baseURL);
    const tokenOptions = getDemoTokenOptionsByAccountName(accountName);
    const cacheKey = buildStorageStateCacheKey(resolvedBaseUrl, tokenOptions.email);
    cachedStorageStates.set(cacheKey, await context.storageState());
}

/**
 * Clear cached `storageState` snapshots (all accounts, or a specific demo account name).
 */
export function clearAuthenticatedStorageStateCache(accountName?: string): void {
    if (accountName === undefined) {
        cachedStorageStates.clear();
        return;
    }
    const tokenOptions = getDemoTokenOptionsByAccountName(accountName);
    const suffix = `::${tokenOptions.email.trim().toLowerCase()}`;
    for (const key of cachedStorageStates.keys()) {
        if (key.endsWith(suffix)) {
            cachedStorageStates.delete(key);
        }
    }
}
