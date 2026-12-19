import { afterEach, describe, expect, it, vi } from 'vitest';

import { authApi } from '@/services/authApi';
import { nativeAuthApi, NativeAuthError } from '@/services/nativeAuthApi';
import { __resetSessionStoreForTests } from '@/services/session/store';

function deferred<T>() {
    let resolve!: (value: T) => void;
    let reject!: (reason?: unknown) => void;
    const promise = new Promise<T>((settle, fail) => {
        resolve = settle;
        reject = fail;
    });
    return { promise, resolve, reject };
}

const SAMPLE_TOKEN_RESPONSE = {
    access_token: 'signed-in-token',
    token_type: 'bearer',
    user: {
        id: 1,
        email: 'user@example.test',
        name: 'Test User',
        role: 'employee',
        role_display_name: 'Employee',
        department_id: null,
        department_name: null,
        permissions: [],
        effective_permissions: [],
        access_scope: 'department' as const,
        scope_label: 'Department',
    },
};

function requestUrl(input: RequestInfo | URL): string {
    return input instanceof Request ? input.url : input.toString();
}

describe('C-A1-18: single-flight CSRF seeding and 403 csrf_validation_failed single retry', () => {
    afterEach(() => {
        vi.restoreAllMocks();
        __resetSessionStoreForTests();
    });

    it('deduplicates concurrent authApi.ensureCsrf calls into a single GET /api/v1/auth/csrf request', async () => {
        const firstGate = deferred<void>();
        let csrfCalls = 0;

        vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
            const url = requestUrl(input);
            if (!url.endsWith('/api/v1/auth/csrf')) {
                throw new Error(`Unexpected fetch call: ${url}`);
            }
            csrfCalls += 1;
            if (csrfCalls === 1) {
                await firstGate.promise;
                return new Response(null, { status: 204, headers: { 'X-CSRF-Token': 'shared-csrf-1' } });
            }
            return new Response(null, { status: 204, headers: { 'X-CSRF-Token': 'fresh-csrf-2' } });
        });

        const concurrent = Promise.all([
            authApi.ensureCsrf(),
            authApi.ensureCsrf(),
            authApi.ensureCsrf(),
        ]);

        await Promise.resolve();
        expect(csrfCalls).toBe(1);

        firstGate.resolve();
        await expect(concurrent).resolves.toEqual(['shared-csrf-1', 'shared-csrf-1', 'shared-csrf-1']);
        expect(csrfCalls).toBe(1);

        await expect(authApi.ensureCsrf()).resolves.toBe('fresh-csrf-2');
        expect(csrfCalls).toBe(2);
    });

    it('isolates caller AbortSignals so aborting one caller does not cancel another sharing csrfInFlight', async () => {
        const csrfGate = deferred<void>();
        let csrfCalls = 0;

        vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
            const url = requestUrl(input);
            if (!url.endsWith('/api/v1/auth/csrf')) {
                throw new Error(`Unexpected fetch call: ${url}`);
            }
            csrfCalls += 1;
            await csrfGate.promise;
            return new Response(null, { status: 204, headers: { 'X-CSRF-Token': 'surviving-csrf' } });
        });

        const controllerA = new AbortController();
        const controllerB = new AbortController();

        const callerA = authApi.ensureCsrf(controllerA.signal);
        const callerB = authApi.ensureCsrf(controllerB.signal);

        controllerA.abort();
        await expect(callerA).rejects.toMatchObject({ name: 'AbortError' });

        csrfGate.resolve();
        await expect(callerB).resolves.toBe('surviving-csrf');
        expect(csrfCalls).toBe(1);
    });

    it('retries authApi.login once via ensureCsrf(true) on 403 csrf_validation_failed and skips retry on non-CSRF 403', async () => {
        let csrfCalls = 0;
        let loginCalls = 0;

        vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
            const url = requestUrl(input);
            if (url.endsWith('/api/v1/auth/csrf')) {
                csrfCalls += 1;
                const token = csrfCalls === 1 ? 'stale-login-csrf' : 'fresh-login-csrf';
                return Promise.resolve(new Response(null, { status: 204, headers: { 'X-CSRF-Token': token } }));
            }
            if (url.endsWith('/api/v1/auth/login')) {
                loginCalls += 1;
                expect(new Headers(init?.headers).get('X-CSRF-Token')).toBe(
                    loginCalls === 1 ? 'stale-login-csrf' : 'fresh-login-csrf',
                );
                if (loginCalls === 1) {
                    return Promise.resolve(new Response(JSON.stringify({
                        detail: { code: 'csrf_validation_failed', message: 'CSRF validation failed' },
                    }), {
                        status: 403,
                        headers: { 'Content-Type': 'application/json' },
                    }));
                }
                return Promise.resolve(new Response(JSON.stringify(SAMPLE_TOKEN_RESPONSE), {
                    status: 200,
                    headers: { 'Content-Type': 'application/json' },
                }));
            }
            throw new Error(`Unexpected fetch call: ${url}`);
        });

        await expect(authApi.login({
            email: 'user@example.test',
            password: 'correct horse battery staple',
        })).resolves.toMatchObject({ access_token: 'signed-in-token' });
        expect(csrfCalls).toBe(2);
        expect(loginCalls).toBe(2);

        vi.restoreAllMocks();
        let nonCsrfLoginCalls = 0;
        vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
            const url = requestUrl(input);
            if (url.endsWith('/api/v1/auth/csrf')) {
                return Promise.resolve(new Response(null, { status: 204, headers: { 'X-CSRF-Token': 'valid-csrf' } }));
            }
            if (url.endsWith('/api/v1/auth/login')) {
                nonCsrfLoginCalls += 1;
                return Promise.resolve(new Response(JSON.stringify({
                    code: 'origin_not_allowed',
                    detail: 'Request origin is not allowed.',
                }), {
                    status: 403,
                    headers: { 'Content-Type': 'application/json' },
                }));
            }
            throw new Error(`Unexpected fetch call: ${url}`);
        });

        await expect(authApi.login({
            email: 'user@example.test',
            password: 'correct horse battery staple',
        })).rejects.toMatchObject({ status: 403 });
        expect(nonCsrfLoginCalls).toBe(1);
    });

    it('retries authApi.logout once on 403 csrf_validation_failed', async () => {
        let csrfCalls = 0;
        let logoutCalls = 0;

        vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
            const url = requestUrl(input);
            if (url.endsWith('/api/v1/auth/csrf')) {
                csrfCalls += 1;
                const token = csrfCalls === 1 ? 'stale-logout-csrf' : 'fresh-logout-csrf';
                return Promise.resolve(new Response(null, { status: 204, headers: { 'X-CSRF-Token': token } }));
            }
            if (url.endsWith('/api/v1/auth/logout')) {
                logoutCalls += 1;
                expect(new Headers(init?.headers).get('X-CSRF-Token')).toBe(
                    logoutCalls === 1 ? 'stale-logout-csrf' : 'fresh-logout-csrf',
                );
                if (logoutCalls === 1) {
                    return Promise.resolve(new Response(JSON.stringify({
                        code: 'csrf_validation_failed',
                        detail: 'CSRF validation failed.',
                    }), {
                        status: 403,
                        headers: { 'Content-Type': 'application/json' },
                    }));
                }
                return Promise.resolve(new Response(JSON.stringify({ message: 'Logged out successfully' }), {
                    status: 200,
                    headers: { 'Content-Type': 'application/json' },
                }));
            }
            throw new Error(`Unexpected fetch call: ${url}`);
        });

        await expect(authApi.logout()).resolves.toBeUndefined();
        expect(csrfCalls).toBe(2);
        expect(logoutCalls).toBe(2);
    });

    it('retries nativeIdentityPost once on pre-handler 403 csrf_validation_failed and stops after one retry', async () => {
        let csrfCalls = 0;
        let postCalls = 0;

        vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
            const url = requestUrl(input);
            if (url.endsWith('/api/v1/auth/csrf')) {
                csrfCalls += 1;
                const token = csrfCalls === 1 ? 'stale-native-csrf' : 'fresh-native-csrf';
                return Promise.resolve(new Response(null, { status: 204, headers: { 'X-CSRF-Token': token } }));
            }
            if (url.endsWith('/api/v1/auth/local/email/confirm')) {
                postCalls += 1;
                expect(new Headers(init?.headers).get('X-CSRF-Token')).toBe(
                    postCalls === 1 ? 'stale-native-csrf' : 'fresh-native-csrf',
                );
                if (postCalls === 1) {
                    return Promise.resolve(new Response(JSON.stringify({
                        detail: { code: 'csrf_validation_failed', message: 'CSRF validation failed' },
                    }), {
                        status: 403,
                        headers: { 'Content-Type': 'application/json' },
                    }));
                }
                return Promise.resolve(new Response(JSON.stringify({ status: 'completed' }), {
                    status: 200,
                    headers: { 'Content-Type': 'application/json' },
                }));
            }
            throw new Error(`Unexpected fetch call: ${url}`);
        });

        await expect(nativeAuthApi.confirmEmail({
            recent_auth_proof: 'proof-1',
            grant: 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb',
        }, { token: 'bearer-token' })).resolves.toEqual({ status: 'completed' });
        expect(csrfCalls).toBe(2);
        expect(postCalls).toBe(2);

        vi.restoreAllMocks();
        let repeatedCsrfPostCalls = 0;
        vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
            const url = requestUrl(input);
            if (url.endsWith('/api/v1/auth/csrf')) {
                return Promise.resolve(new Response(null, { status: 204, headers: { 'X-CSRF-Token': 'always-stale' } }));
            }
            if (url.endsWith('/api/v1/auth/local/email/confirm')) {
                repeatedCsrfPostCalls += 1;
                return Promise.resolve(new Response(JSON.stringify({
                    detail: { code: 'csrf_validation_failed', message: 'CSRF validation failed' },
                }), {
                    status: 403,
                    headers: { 'Content-Type': 'application/json' },
                }));
            }
            throw new Error(`Unexpected fetch call: ${url}`);
        });

        await expect(nativeAuthApi.confirmEmail({
            recent_auth_proof: 'proof-2',
            grant: 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb',
        }, { token: 'bearer-token' })).rejects.toEqual(new NativeAuthError('forbidden'));
        expect(repeatedCsrfPostCalls).toBe(2);
    });

    it('never retries nativeIdentityPost on lost network responses or non-CSRF 403 errors', async () => {
        let networkPostCalls = 0;
        vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
            const url = requestUrl(input);
            if (url.endsWith('/api/v1/auth/csrf')) {
                return Promise.resolve(new Response(null, { status: 204, headers: { 'X-CSRF-Token': 'csrf-net' } }));
            }
            if (url.endsWith('/api/v1/auth/local/password/reset/complete')) {
                networkPostCalls += 1;
                return Promise.reject(new TypeError('Failed to fetch'));
            }
            throw new Error(`Unexpected fetch call: ${url}`);
        });

        await expect(nativeAuthApi.resetComplete({
            grant: 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb',
            password: 'A strong reset passphrase 123',
        })).rejects.toEqual(new NativeAuthError('uncertain'));
        expect(networkPostCalls).toBe(1);

        vi.restoreAllMocks();
        let forbiddenPostCalls = 0;
        vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
            const url = requestUrl(input);
            if (url.endsWith('/api/v1/auth/csrf')) {
                return Promise.resolve(new Response(null, { status: 204, headers: { 'X-CSRF-Token': 'csrf-origin' } }));
            }
            if (url.endsWith('/api/v1/auth/local/password/reset/complete')) {
                forbiddenPostCalls += 1;
                return Promise.resolve(new Response(JSON.stringify({
                    detail: { code: 'origin_not_allowed', message: 'Request origin is not allowed' },
                }), {
                    status: 403,
                    headers: { 'Content-Type': 'application/json' },
                }));
            }
            throw new Error(`Unexpected fetch call: ${url}`);
        });

        await expect(nativeAuthApi.resetComplete({
            grant: 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb',
            password: 'A strong reset passphrase 123',
        })).rejects.toEqual(new NativeAuthError('forbidden'));
        expect(forbiddenPostCalls).toBe(1);
    });
});
