import { describe, it, expect, vi, afterEach } from 'vitest';

const { handleRedirectMock } = vi.hoisted(() => ({
    handleRedirectMock: vi.fn<() => Promise<{ idToken: string; state?: string } | null>>(),
}));

vi.mock('@/services/entraAuth', () => ({
    entraAuth: {
        handleRedirect: handleRedirectMock,
    },
}));

import { StrictMode } from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { http, HttpResponse } from 'msw';

import { server } from '@test/mocks/server';
import { mockAuthUser } from '@test/mocks/handlers';
import SsoCallbackPage from '@/pages/SsoCallbackPage';
import { clearAccessToken, getAccessToken } from '@test/accessTokenStoreHarness';

afterEach(() => {
    vi.restoreAllMocks();
    handleRedirectMock.mockReset();
    clearAccessToken();
    window.history.replaceState({}, '', '/');
});

describe('SsoCallbackPage', () => {
    it('exchanges id_token and stores RiskHub JWT', async () => {
        clearAccessToken();
        handleRedirectMock.mockResolvedValue({
            idToken: 'id-token',
            state: 'server-state',
        });

        server.use(
            http.post('*/api/v1/auth/sso/exchange', async ({ request }) => {
                const body = await request.json();
                expect(body).toEqual({ id_token: 'id-token', state: 'server-state' });
                return HttpResponse.json({
                    access_token: 'riskhub-jwt',
                    token_type: 'bearer',
                    user: mockAuthUser,
                });
            }),
        );

        render(
            <MemoryRouter initialEntries={['/auth/sso/callback']}>
                <Routes>
                    <Route path="/auth/sso/callback" element={<SsoCallbackPage />} />
                    <Route path="/" element={<div>Dashboard Home</div>} />
                    <Route path="/login" element={<div>Login</div>} />
                </Routes>
            </MemoryRouter>
        );

        await waitFor(() => {
            expect(getAccessToken()).toBe('riskhub-jwt');
        });

        expect(await screen.findByText('Dashboard Home')).toBeInTheDocument();
    });

    it('returns to login without exchanging when redirect state is missing', async () => {
        clearAccessToken();
        let exchangeCalls = 0;
        handleRedirectMock.mockResolvedValue({ idToken: 'id-token' });

        server.use(
            http.post('*/api/v1/auth/sso/exchange', () => {
                exchangeCalls += 1;
                return Promise.resolve(HttpResponse.json({ detail: 'should not be called' }, { status: 500 }));
            }),
        );

        render(
            <MemoryRouter initialEntries={['/auth/sso/callback']}>
                <Routes>
                    <Route path="/auth/sso/callback" element={<SsoCallbackPage />} />
                    <Route path="/login" element={<div>Login</div>} />
                </Routes>
            </MemoryRouter>
        );

        expect(await screen.findByText('Login')).toBeInTheDocument();
        expect(exchangeCalls).toBe(0);
        expect(getAccessToken()).toBeNull();
    });

    it('shows the existing callback error when SSO exchange is denied', async () => {
        clearAccessToken();
        handleRedirectMock.mockResolvedValue({
            idToken: 'id-token',
            state: 'server-state',
        });

        server.use(
            http.post('*/api/v1/auth/sso/exchange', () => Promise.resolve((
                HttpResponse.json(
                    { detail: 'Email domain not allowed', code: 'email_domain_not_allowed' },
                    { status: 403 },
                )
            ))),
        );

        render(
            <MemoryRouter initialEntries={['/auth/sso/callback']}>
                <Routes>
                    <Route path="/auth/sso/callback" element={<SsoCallbackPage />} />
                    <Route path="/login" element={<div>Login</div>} />
                </Routes>
            </MemoryRouter>
        );

        expect(await screen.findByText('Sign-in failed')).toBeInTheDocument();
        expect(screen.getByText('Single sign-on failed. Please try again.')).toBeInTheDocument();
        expect(getAccessToken()).toBeNull();
    });

    it('exchanges once under React StrictMode double-mount', async () => {
        clearAccessToken();
        let exchangeCalls = 0;
        handleRedirectMock.mockClear();
        handleRedirectMock.mockResolvedValue({
            idToken: 'strict-id-token',
            state: 'strict-state',
        });

        server.use(
            http.post('*/api/v1/auth/sso/exchange', () => {
                exchangeCalls += 1;
                return HttpResponse.json({
                    access_token: 'strict-jwt',
                    token_type: 'bearer',
                    user: mockAuthUser,
                });
            }),
        );

        render(
            <StrictMode>
                <MemoryRouter initialEntries={['/auth/sso/callback']}>
                    <Routes>
                        <Route path="/auth/sso/callback" element={<SsoCallbackPage />} />
                        <Route path="/" element={<div>Dashboard Home</div>} />
                        <Route path="/login" element={<div>Login</div>} />
                    </Routes>
                </MemoryRouter>
            </StrictMode>,
        );

        expect(await screen.findByText('Dashboard Home')).toBeInTheDocument();
        expect(handleRedirectMock).toHaveBeenCalledTimes(1);
        expect(exchangeCalls).toBe(1);
        expect(getAccessToken()).toBe('strict-jwt');
    });

    it('cancels session application if unmounted while redirect or exchange is in flight', async () => {
        clearAccessToken();
        let resolveRedirect!: (value: { idToken: string; state: string }) => void;
        let exchangeCalls = 0;
        handleRedirectMock.mockImplementation(
            () => new Promise((resolve) => {
                resolveRedirect = resolve;
            }),
        );

        server.use(
            http.post('*/api/v1/auth/sso/exchange', () => {
                exchangeCalls += 1;
                return HttpResponse.json({
                    access_token: 'late-jwt',
                    token_type: 'bearer',
                    user: mockAuthUser,
                });
            }),
        );

        const view = render(
            <MemoryRouter initialEntries={['/auth/sso/callback']}>
                <Routes>
                    <Route path="/auth/sso/callback" element={<SsoCallbackPage />} />
                    <Route path="/" element={<div>Dashboard Home</div>} />
                </Routes>
            </MemoryRouter>,
        );

        view.unmount();
        resolveRedirect({ idToken: 'late-id-token', state: 'late-state' });
        await Promise.resolve();
        await Promise.resolve();

        expect(exchangeCalls).toBe(0);
        expect(getAccessToken()).toBeNull();
    });

    it('ignores and replaces a stalled prior callback flight when navigating to a new callback URL', async () => {
        clearAccessToken();
        let resolveFirstRedirect!: (value: { idToken: string; state: string }) => void;
        const exchangeStates: string[] = [];
        handleRedirectMock.mockReset();
        handleRedirectMock
            .mockImplementationOnce(
                () => new Promise((resolve) => {
                    resolveFirstRedirect = resolve;
                }),
            )
            .mockResolvedValueOnce({
                idToken: 'second-id-token',
                state: 'second-state',
            });

        server.use(
            http.post('*/api/v1/auth/sso/exchange', async ({ request }) => {
                const body = await request.json() as { id_token: string; state: string };
                exchangeStates.push(body.state);
                return HttpResponse.json({
                    access_token: body.state === 'second-state' ? 'fresh-jwt' : 'stale-jwt',
                    token_type: 'bearer',
                    user: mockAuthUser,
                });
            }),
        );

        window.history.replaceState({}, '', '/auth/sso/callback?code=first#state=1');
        const firstView = render(
            <MemoryRouter initialEntries={['/auth/sso/callback?code=first#state=1']}>
                <Routes>
                    <Route path="/auth/sso/callback" element={<SsoCallbackPage />} />
                    <Route path="/" element={<div>Dashboard Home</div>} />
                </Routes>
            </MemoryRouter>,
        );
        firstView.unmount();

        window.history.replaceState({}, '', '/auth/sso/callback?code=second#state=2');
        render(
            <MemoryRouter initialEntries={['/auth/sso/callback?code=second#state=2']}>
                <Routes>
                    <Route path="/auth/sso/callback" element={<SsoCallbackPage />} />
                    <Route path="/" element={<div>Dashboard Home</div>} />
                </Routes>
            </MemoryRouter>,
        );

        expect(await screen.findByText('Dashboard Home')).toBeInTheDocument();
        expect(handleRedirectMock).toHaveBeenCalledTimes(2);
        expect(getAccessToken()).toBe('fresh-jwt');

        // Settling the stalled first redirect must not exchange or overwrite the newer session.
        resolveFirstRedirect({ idToken: 'first-id-token', state: 'first-state' });
        await Promise.resolve();
        await Promise.resolve();

        expect(exchangeStates).toEqual(['second-state']);
        expect(getAccessToken()).toBe('fresh-jwt');
    });
});
