import { clearAccessToken } from '@test/accessTokenStoreHarness';
import { beforeEach, describe, it, expect, vi } from 'vitest';

vi.mock('@/services/session/coordinator', () => ({
    clearAuthenticatedSession: vi.fn(),
    getSessionOwnershipSnapshot: vi.fn(() => ({ generation: 0, principalId: null })),
    isSessionOwnershipCurrent: vi.fn(() => true),
    trySilentSessionRefresh: vi.fn(async () => {
        const { setAccessToken } = await import('@test/accessTokenStoreHarness');
        setAccessToken('refreshed-token');
        return 'refreshed-token';
    }),
}));

import { http, HttpResponse } from 'msw';

import { server } from '@test/mocks/server';
import { z } from '@/services/api/schemas';
import { apiClient } from '@/services/apiClient';
import { trySilentSessionRefresh } from '@/services/session/coordinator';

const okSchema = z.object({ ok: z.boolean() }).passthrough();

describe('apiClient 401 recovery', () => {
    beforeEach(() => {
        clearAccessToken();
        vi.clearAllMocks();
    });

    it('attempts a silent session refresh once and retries the request', async () => {
        let calls = 0;
        let secondAuthHeader: string | null = null;

        server.use(
            http.get('*/api/v1/test-401', ({ request }) => {
                calls += 1;
                if (calls === 1) {
                    return new HttpResponse(null, { status: 401 });
                }
                secondAuthHeader = request.headers.get('authorization');
                return HttpResponse.json({ ok: true });
            }),
        );

        const response = await apiClient.get('/test-401', { schema: okSchema });
        expect(response.ok).toBe(true);
        expect(trySilentSessionRefresh).toHaveBeenCalledTimes(1);
        expect(secondAuthHeader).toBe('Bearer refreshed-token');
    });

    it('does not redirect the browser when silent session refresh fails', async () => {
        vi.mocked(trySilentSessionRefresh).mockResolvedValueOnce(null);

        server.use(
            http.get('*/api/v1/test-401-fail', () => new HttpResponse(null, { status: 401 })),
        );

        const originalHref = window.location.href;

        await expect(apiClient.get('/test-401-fail', { schema: okSchema })).rejects.toMatchObject({
            status: 401,
        });
        expect(window.location.href).toBe(originalHref);
    });

    it('retries blob downloads through the same 401 recovery path', async () => {
        let calls = 0;
        let secondAuthHeader: string | null = null;

        server.use(
            http.get('*/api/v1/test-blob-401', ({ request }) => {
                calls += 1;
                if (calls === 1) {
                    return new HttpResponse(null, { status: 401 });
                }
                secondAuthHeader = request.headers.get('authorization');
                return new HttpResponse('csv-data', {
                    status: 200,
                    headers: { 'Content-Type': 'text/csv' },
                });
            }),
        );

        const response = await apiClient.getBlob('/test-blob-401');
        expect(response.blob).toBeInstanceOf(Blob);
        expect(response.blob.type).toBe('text/csv');
        expect(trySilentSessionRefresh).toHaveBeenCalledTimes(1);
        expect(secondAuthHeader).toBe('Bearer refreshed-token');
    });

    it('re-invokes resolveHeaders after a 401 silent refresh so retried /auth/connections POSTs send rotated CSRF tokens', async () => {
        let calls = 0;
        const observedCsrf: Array<string | null> = [];
        const observedAuth: Array<string | null> = [];
        const observedCustom: Array<string | null> = [];
        const resolveHeaders = vi.fn<() => Promise<HeadersInit>>()
            .mockResolvedValueOnce({ 'X-CSRF-Token': 'csrf-before-refresh' })
            .mockResolvedValueOnce({ 'X-CSRF-Token': 'csrf-after-refresh' });

        server.use(
            http.post('*/api/v1/auth/connections/plans/123', ({ request }) => {
                calls += 1;
                observedCsrf.push(request.headers.get('x-csrf-token'));
                observedAuth.push(request.headers.get('authorization'));
                observedCustom.push(request.headers.get('x-custom-header'));
                if (calls === 1) {
                    return new HttpResponse(null, { status: 401 });
                }
                return HttpResponse.json({ ok: true });
            }),
        );

        const response = await apiClient.post(
            '/auth/connections/plans/123',
            { decision: 'confirm' },
            {
                schema: okSchema,
                headers: { 'X-Custom-Header': 'preserved' },
                resolveHeaders,
            },
        );

        expect(response.ok).toBe(true);
        expect(trySilentSessionRefresh).toHaveBeenCalledTimes(1);
        expect(resolveHeaders).toHaveBeenCalledTimes(2);
        expect(observedCsrf).toEqual(['csrf-before-refresh', 'csrf-after-refresh']);
        expect(observedAuth[1]).toBe('Bearer refreshed-token');
        expect(observedCustom).toEqual(['preserved', 'preserved']);
    });

    it('re-invokes resolveHeaders after a 401 silent refresh for postBlob on /auth/connections/downloads/*', async () => {
        let calls = 0;
        const observedCsrf: Array<string | null> = [];
        const resolveHeaders = vi.fn<() => Promise<HeadersInit>>()
            .mockResolvedValueOnce({ 'X-CSRF-Token': 'csrf-download-1' })
            .mockResolvedValueOnce({ 'X-CSRF-Token': 'csrf-download-2' });

        server.use(
            http.post('*/api/v1/auth/connections/downloads/123', ({ request }) => {
                calls += 1;
                observedCsrf.push(request.headers.get('x-csrf-token'));
                if (calls === 1) {
                    return new HttpResponse(null, { status: 401 });
                }
                return new HttpResponse('col1\nval1\n', {
                    status: 200,
                    headers: { 'Content-Type': 'text/csv' },
                });
            }),
        );

        const response = await apiClient.postBlob(
            '/auth/connections/downloads/123',
            { proof: 'a'.repeat(64) },
            { resolveHeaders },
        );

        expect(response.blob).toBeInstanceOf(Blob);
        expect(trySilentSessionRefresh).toHaveBeenCalledTimes(1);
        expect(resolveHeaders).toHaveBeenCalledTimes(2);
        expect(observedCsrf).toEqual(['csrf-download-1', 'csrf-download-2']);
    });
});
