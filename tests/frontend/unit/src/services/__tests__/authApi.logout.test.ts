import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { clearAccessToken, getAccessToken, setAccessToken } from '@test/accessTokenStoreHarness';
import { authApi } from '@/services/authApi';
import { AuthRequestError } from '@/services/authRequest';
import {
    __resetAuthSessionCoordinatorForTests,
    __resetSilentSessionRefreshForTests,
    applyAuthenticatedSession,
} from '@/services/session/coordinator';
import { getSessionSnapshot } from '@/services/session/store';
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

const otherUser = {
    ...refreshedUser,
    id: 42,
    email: 'other@example.test',
    name: 'Other Member',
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

    it('clears the dead local session and rejects with 401 when silent refresh also fails', async () => {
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
        expect(getAccessToken()).toBeNull();
        expect(getSessionSnapshot().user).toBeNull();
        expect(document.cookie).not.toContain('riskhub_refresh_hint=1');
    });

    it('clears the dead local session and rejects with 401 when retried logout-all also returns 401', async () => {
        setAccessToken('expired-token');
        __setRefreshSessionHintForTests();

        vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
            const url = (input instanceof Request ? input.url : input.toString());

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
                return Promise.resolve(new Response(JSON.stringify({ detail: 'Session revoked' }), {
                    status: 401,
                    headers: { 'Content-Type': 'application/json' },
                }));
            }

            throw new Error(`Unexpected fetch call: ${url}`);
        });

        await expect(authApi.logoutAll()).rejects.toSatisfy(
            (error: unknown) => error instanceof AuthRequestError && error.status === 401,
        );
        expect(getAccessToken()).toBeNull();
        expect(getSessionSnapshot().user).toBeNull();
        expect(document.cookie).not.toContain('riskhub_refresh_hint=1');
    });

    it('preserves local session state when silent refresh fails with a transient 503', async () => {
        setAccessToken('expired-token');
        __setRefreshSessionHintForTests();

        vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
            const url = (input instanceof Request ? input.url : input.toString());

            if (url.endsWith('/api/v1/auth/csrf')) {
                return Promise.resolve(new Response(null, {
                    status: 204,
                    headers: { 'X-CSRF-Token': 'fresh-csrf-token' },
                }));
            }

            if (url.endsWith('/api/v1/auth/refresh')) {
                return Promise.resolve(new Response(JSON.stringify({ detail: 'Auth temporarily unavailable' }), {
                    status: 503,
                    headers: { 'Content-Type': 'application/json' },
                }));
            }

            if (url.endsWith('/api/v1/auth/logout-all')) {
                return Promise.resolve(new Response(JSON.stringify({ detail: 'Token expired' }), {
                    status: 401,
                    headers: { 'Content-Type': 'application/json' },
                }));
            }

            throw new Error(`Unexpected fetch call: ${url}`);
        });

        await expect(authApi.logoutAll()).rejects.toSatisfy(
            (error: unknown) => (
                error instanceof AuthRequestError
                && error.code === 'AUTH_SERVICE_UNAVAILABLE'
                && error.status === 503
            ),
        );
        expect(getAccessToken()).toBe('expired-token');
        expect(document.cookie).toContain('riskhub_refresh_hint=1');
    });

    it('preserves local session state when silent refresh times out', async () => {
        setAccessToken('expired-token');
        __setRefreshSessionHintForTests();

        vi.spyOn(authApi, 'refresh').mockRejectedValueOnce(new AuthRequestError({
            code: 'AUTH_REQUEST_TIMEOUT',
            message: 'Auth request timed out',
            rawMessage: 'Auth request timed out',
        }));

        vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
            const url = (input instanceof Request ? input.url : input.toString());
            if (url.endsWith('/api/v1/auth/logout-all')) {
                return Promise.resolve(new Response(JSON.stringify({ detail: 'Token expired' }), {
                    status: 401,
                    headers: { 'Content-Type': 'application/json' },
                }));
            }
            throw new Error(`Unexpected fetch call: ${url}`);
        });

        await expect(authApi.logoutAll()).rejects.toSatisfy(
            (error: unknown) => (
                error instanceof AuthRequestError
                && error.code === 'AUTH_REQUEST_TIMEOUT'
            ),
        );
        expect(getAccessToken()).toBe('expired-token');
        expect(document.cookie).toContain('riskhub_refresh_hint=1');
    });

    it('does not clear a new principal session when another login occurs mid-flight during logout-all', async () => {
        applyAuthenticatedSession({
            access_token: 'principal-a-token',
            token_type: 'bearer',
            user: refreshedUser,
        });
        __setRefreshSessionHintForTests();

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
                applyAuthenticatedSession({
                    access_token: 'principal-b-token',
                    token_type: 'bearer',
                    user: otherUser,
                });
                return Promise.resolve(new Response(JSON.stringify({ detail: 'Refresh token expired' }), {
                    status: 401,
                    headers: { 'Content-Type': 'application/json' },
                }));
            }

            if (url.endsWith('/api/v1/auth/logout-all')) {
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
        expect(refreshCalls).toBe(1);
        expect(getAccessToken()).toBe('principal-b-token');
        expect(getSessionSnapshot().user?.id).toBe(otherUser.id);
        expect(document.cookie).toContain('riskhub_refresh_hint=1');
    });
});
