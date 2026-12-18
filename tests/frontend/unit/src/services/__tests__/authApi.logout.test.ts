import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { clearAccessToken, getAccessToken, setAccessToken } from '@test/accessTokenStoreHarness';
import { authApi } from '@/services/authApi';
import { AuthRequestError } from '@/services/authRequest';
import {
    __resetAuthSessionCoordinatorForTests,
    __resetSilentSessionRefreshForTests,
} from '@/services/session/coordinator';
import { clearRefreshSessionHint, __setRefreshSessionHintForTests } from '@/services/session/sessionStorage';

const refreshedUser = {
    id: 7,
    email: 'member@example.test',
    name: 'Test Member',
    role: 'employee',
    role_display_name: 'Employee',
    permissions: [],
    effective_permissions: [],
    access_scope: 'manager' as const,
    scope_label: 'Personal',
};

describe('authApi logout responses', () => {
    beforeEach(() => {
        vi.restoreAllMocks();
        clearAccessToken();
        clearRefreshSessionHint();
        __resetSilentSessionRefreshForTests();
        __resetAuthSessionCoordinatorForTests();
    });

    afterEach(() => {
        clearAccessToken();
        clearRefreshSessionHint();
        __resetSilentSessionRefreshForTests();
        __resetAuthSessionCoordinatorForTests();
    });

    it('accepts logout-all JSON success payloads and clears local session state', async () => {
        setAccessToken('active-token');
        __setRefreshSessionHintForTests();

        vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
            const url = (input instanceof Request ? input.url : input.toString());
            if (!url.endsWith('/api/v1/auth/logout-all')) {
                throw new Error(`Unexpected fetch call: ${url}`);
            }
            return Promise.resolve(new Response(JSON.stringify({
                message: 'Logged out from all devices',
                revoked_sessions: 3,
            }), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
            }));
        });

        await expect(authApi.logoutAll()).resolves.toBeUndefined();
        expect(getAccessToken()).toBeNull();
        expect(document.cookie).not.toContain('riskhub_refresh_hint=1');
        expect(document.cookie).not.toContain('riskhub_csrf_token=');
    });

    it('silently refreshes once and retries logout-all when the access token has expired', async () => {
        setAccessToken('expired-token');
        __setRefreshSessionHintForTests();

        const logoutAuthHeaders: Array<string | null> = [];
        let refreshCalls = 0;

        vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
            const url = (input instanceof Request ? input.url : input.toString());
            const headers = new Headers(init?.headers ?? (input instanceof Request ? input.headers : undefined));

            if (url.endsWith('/api/v1/auth/csrf')) {
                return Promise.resolve(new Response(null, {
                    status: 204,
                    headers: { 'X-CSRF-Token': 'fresh-csrf-token' },
                }));
            }

            if (url.endsWith('/api/v1/auth/refresh')) {
                refreshCalls += 1;
                expect(headers.get('X-CSRF-Token')).toBe('fresh-csrf-token');
                return Promise.resolve(new Response(JSON.stringify({
                    access_token: 'refreshed-token',
                    token_type: 'bearer',
                    user: refreshedUser,
                }), {
                    status: 200,
                    headers: { 'Content-Type': 'application/json' },
                }));
            }

            if (url.endsWith('/api/v1/auth/logout-all')) {
                const authHeader = headers.get('Authorization');
                logoutAuthHeaders.push(authHeader);
                if (authHeader === 'Bearer expired-token') {
                    return Promise.resolve(new Response(JSON.stringify({ detail: 'Token expired' }), {
                        status: 401,
                        headers: { 'Content-Type': 'application/json' },
                    }));
                }
                if (authHeader === 'Bearer refreshed-token') {
                    return Promise.resolve(new Response(JSON.stringify({
                        message: 'Logged out from all devices',
                        revoked_sessions: 2,
                    }), {
                        status: 200,
                        headers: { 'Content-Type': 'application/json' },
                    }));
                }
            }

            throw new Error(`Unexpected fetch call: ${url}`);
        });

        await expect(authApi.logoutAll()).resolves.toBeUndefined();
        expect(refreshCalls).toBe(1);
        expect(logoutAuthHeaders).toEqual(['Bearer expired-token', 'Bearer refreshed-token']);
        expect(getAccessToken()).toBeNull();
        expect(document.cookie).not.toContain('riskhub_refresh_hint=1');
    });

    it('silently refreshes when no access token is present before calling logout-all', async () => {
        __setRefreshSessionHintForTests();

        const logoutAuthHeaders: Array<string | null> = [];

        vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
            const url = (input instanceof Request ? input.url : input.toString());
            const headers = new Headers(init?.headers ?? (input instanceof Request ? input.headers : undefined));

            if (url.endsWith('/api/v1/auth/csrf')) {
                return Promise.resolve(new Response(null, {
                    status: 204,
                    headers: { 'X-CSRF-Token': 'fresh-csrf-token' },
                }));
            }

            if (url.endsWith('/api/v1/auth/refresh')) {
                return Promise.resolve(new Response(JSON.stringify({
                    access_token: 'refreshed-token',
                    token_type: 'bearer',
                    user: refreshedUser,
                }), {
                    status: 200,
                    headers: { 'Content-Type': 'application/json' },
                }));
            }

            if (url.endsWith('/api/v1/auth/logout-all')) {
                logoutAuthHeaders.push(headers.get('Authorization'));
                return Promise.resolve(new Response(JSON.stringify({
                    message: 'Logged out from all devices',
                    revoked_sessions: 1,
                }), {
                    status: 200,
                    headers: { 'Content-Type': 'application/json' },
                }));
            }

            throw new Error(`Unexpected fetch call: ${url}`);
        });

        await expect(authApi.logoutAll()).resolves.toBeUndefined();
        expect(logoutAuthHeaders).toEqual(['Bearer refreshed-token']);
        expect(getAccessToken()).toBeNull();
    });

    it('throws cleanly without pretending logout-all succeeded when silent refresh also fails', async () => {
        setAccessToken('expired-token');
        __setRefreshSessionHintForTests();

        let logoutCalls = 0;
        let refreshCalls = 0;

        vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
            const url = (input instanceof Request ? input.url : input.toString());

            if (url.endsWith('/api/v1/auth/csrf')) {
                return Promise.resolve(new Response(null, {
                    status: 204,
                    headers: { 'X-CSRF-Token': 'fresh-csrf-token' },
                }));
            }

            if (url.endsWith('/api/v1/auth/refresh')) {
                refreshCalls += 1;
                return Promise.resolve(new Response(JSON.stringify({ detail: 'Refresh token expired' }), {
                    status: 401,
                    headers: { 'Content-Type': 'application/json' },
                }));
            }

            if (url.endsWith('/api/v1/auth/logout-all')) {
                logoutCalls += 1;
                return Promise.resolve(new Response(JSON.stringify({ detail: 'Token expired' }), {
                    status: 401,
                    headers: { 'Content-Type': 'application/json' },
                }));
            }

            throw new Error(`Unexpected fetch call: ${url}`);
        });

        await expect(authApi.logoutAll()).rejects.toSatisfy(
            (error: unknown) => error instanceof AuthRequestError && error.status === 401,
        );
        expect(logoutCalls).toBe(1);
        expect(refreshCalls).toBe(1);
        expect(getAccessToken()).toBe('expired-token');
    });
});
