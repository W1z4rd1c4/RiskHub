import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Page } from '@playwright/test';

import {
    clearDemoTokenCache,
    getDemoToken,
    getVendorByRegistration,
    listNotificationsByAccountName,
} from '../../../e2e/helpers/api-auth';
import { logout } from '../../../e2e/helpers/login';

function jsonResponse(body: unknown, status = 200): Response {
    return new Response(JSON.stringify(body), {
        status,
        headers: { 'Content-Type': 'application/json' },
    });
}

describe('E2E API demo token cache & 401 retry hardening', () => {
    const originalWorkers = process.env.PLAYWRIGHT_WORKERS;

    beforeEach(() => {
        delete process.env.PLAYWRIGHT_WORKERS;
        clearDemoTokenCache();
    });

    afterEach(() => {
        vi.restoreAllMocks();
        clearDemoTokenCache();
        if (originalWorkers === undefined) {
            delete process.env.PLAYWRIGHT_WORKERS;
        } else {
            process.env.PLAYWRIGHT_WORKERS = originalWorkers;
        }
    });

    it('prevents an in-flight demo-login promise started before clearDemoTokenCache from poisoning opt-in cache', async () => {
        let resolveFirstLogin!: (response: Response) => void;
        let loginCalls = 0;

        vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
            const url = input instanceof Request ? input.url : input.toString();
            if (url.endsWith('/api/v1/auth/config')) {
                return Promise.resolve(jsonResponse({ demo_login_enabled: true, auth_mode: 'hybrid_dev' }));
            }
            if (url.endsWith('/api/v1/auth/demo-login') && init?.method === 'POST') {
                loginCalls += 1;
                if (loginCalls === 1) {
                    return new Promise<Response>((resolve) => {
                        resolveFirstLogin = resolve;
                    });
                }
                return Promise.resolve(jsonResponse({ access_token: `fresh-token-${loginCalls}` }));
            }
            return Promise.reject(new Error(`Unexpected fetch call: ${url}`));
        });

        const firstPromise = getDemoToken({ email: 'risk.manager@riskhub.local', useCache: true });

        // Wait a microtask tick so /auth/config completes and /demo-login is in flight.
        await vi.waitFor(() => {
            expect(loginCalls).toBe(1);
        });

        // Simulate logout/revocation clearing cache while the first demo-login is still in flight.
        clearDemoTokenCache();

        // Now resolve the stale in-flight request.
        resolveFirstLogin(jsonResponse({ access_token: 'stale-token-1' }));
        await expect(firstPromise).resolves.toBe('stale-token-1');

        // Next call MUST NOT get the stale token from cache; it must mint a fresh token.
        await expect(getDemoToken({ email: 'risk.manager@riskhub.local', useCache: true })).resolves.toBe(
            'fresh-token-2',
        );
        expect(loginCalls).toBe(2);

        // Third call reuses the newly cached fresh token.
        await expect(getDemoToken({ email: 'risk.manager@riskhub.local', useCache: true })).resolves.toBe(
            'fresh-token-2',
        );
        expect(loginCalls).toBe(2);
    });

    it('defaults direct getDemoToken() to uncached even when PLAYWRIGHT_WORKERS is unset while caching /auth/config', async () => {
        let configCalls = 0;
        let loginCalls = 0;

        vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
            const url = input instanceof Request ? input.url : input.toString();
            if (url.endsWith('/api/v1/auth/config')) {
                configCalls += 1;
                return Promise.resolve(jsonResponse({ demo_login_enabled: true, auth_mode: 'hybrid_dev' }));
            }
            if (url.endsWith('/api/v1/auth/demo-login') && init?.method === 'POST') {
                loginCalls += 1;
                return Promise.resolve(jsonResponse({ access_token: `worker-token-${loginCalls}` }));
            }
            return Promise.reject(new Error(`Unexpected fetch call: ${url}`));
        });

        // Direct callers never receive a stale revoked token across direct UI logouts or parallel workers.
        await expect(getDemoToken({ email: 'cro@riskhub.local' })).resolves.toBe('worker-token-1');
        await expect(getDemoToken({ email: 'cro@riskhub.local' })).resolves.toBe('worker-token-2');

        expect(configCalls).toBe(1);
        expect(loginCalls).toBe(2);

        // Explicit useCache: true opts into caching for 401-retrying wrappers.
        await expect(getDemoToken({ email: 'cro@riskhub.local', useCache: true })).resolves.toBe('worker-token-3');
        await expect(getDemoToken({ email: 'cro@riskhub.local', useCache: true })).resolves.toBe('worker-token-3');
        expect(configCalls).toBe(1);
        expect(loginCalls).toBe(3);
    });

    it('uses opt-in cache in authenticated API helpers and evicts + retries once on 401', async () => {
        let loginCalls = 0;
        const observedAuthHeaders: string[] = [];

        vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
            const url = input instanceof Request ? input.url : input.toString();
            if (url.endsWith('/api/v1/auth/config')) {
                return Promise.resolve(jsonResponse({ demo_login_enabled: true, auth_mode: 'hybrid_dev' }));
            }
            if (url.endsWith('/api/v1/auth/demo-login') && init?.method === 'POST') {
                loginCalls += 1;
                return Promise.resolve(jsonResponse({ access_token: `token-v${loginCalls}` }));
            }
            if (url.includes('/api/v1/vendors?')) {
                const headers = new Headers(init?.headers);
                const auth = headers.get('Authorization') ?? '';
                observedAuthHeaders.push(auth);
                if (auth === 'Bearer token-v1') {
                    return Promise.resolve(jsonResponse({ detail: 'Session revoked' }, 401));
                }
                return Promise.resolve(jsonResponse({
                    items: [{ id: 42, registration_id: 'V-RETRY', is_archived: false }],
                }));
            }
            if (url.includes('/api/v1/notifications?')) {
                const headers = new Headers(init?.headers);
                const auth = headers.get('Authorization') ?? '';
                observedAuthHeaders.push(auth);
                return Promise.resolve(jsonResponse({ detail: 'Still revoked' }, 401));
            }
            return Promise.reject(new Error(`Unexpected fetch call: ${url}`));
        });

        // Pre-populate opt-in cache with token-v1 (which will be treated as revoked).
        await expect(getDemoToken({ email: 'risk.manager@riskhub.local', useCache: true })).resolves.toBe('token-v1');

        // getVendorByRegistration hits 401 with token-v1, evicts cache, mints token-v2, and succeeds on retry.
        const vendor = await getVendorByRegistration('V-RETRY');
        expect(vendor).toEqual({ id: 42, registration_id: 'V-RETRY', is_archived: false });
        expect(loginCalls).toBe(2);
        expect(observedAuthHeaders).toEqual(['Bearer token-v1', 'Bearer token-v2']);

        // Subsequent helper call reuses cached token-v2 without re-minting.
        const vendorAgain = await getVendorByRegistration('V-RETRY');
        expect(vendorAgain).toEqual({ id: 42, registration_id: 'V-RETRY', is_archived: false });
        expect(loginCalls).toBe(2);

        // Persistent 401 retries exactly once and throws without looping.
        observedAuthHeaders.length = 0;
        await expect(listNotificationsByAccountName('Anna Kowalski')).rejects.toThrow(
            "Failed to load notifications for 'Anna Kowalski': 401",
        );
        expect(observedAuthHeaders).toEqual(['Bearer token-v3', 'Bearer token-v4']);
    });

    it('clears opt-in cached demo tokens when UI logout() runs', async () => {
        let loginCalls = 0;
        vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
            const url = input instanceof Request ? input.url : input.toString();
            if (url.endsWith('/api/v1/auth/config')) {
                return Promise.resolve(jsonResponse({ demo_login_enabled: true, auth_mode: 'hybrid_dev' }));
            }
            if (url.endsWith('/api/v1/auth/demo-login') && init?.method === 'POST') {
                loginCalls += 1;
                return Promise.resolve(jsonResponse({ access_token: `token-${loginCalls}` }));
            }
            return Promise.reject(new Error(`Unexpected fetch call: ${url}`));
        });

        await expect(getDemoToken({ email: 'risk.manager@riskhub.local', useCache: true })).resolves.toBe('token-1');
        expect(loginCalls).toBe(1);

        const fakePage = {
            click: vi.fn().mockResolvedValue(undefined),
            waitForURL: vi.fn().mockResolvedValue(undefined),
        } as unknown as Page;

        await logout(fakePage);

        await expect(getDemoToken({ email: 'risk.manager@riskhub.local', useCache: true })).resolves.toBe('token-2');
        expect(loginCalls).toBe(2);
    });
});
