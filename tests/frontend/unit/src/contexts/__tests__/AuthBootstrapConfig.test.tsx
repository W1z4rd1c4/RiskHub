import { act, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

import { ProtectedRoute } from '@/App';
import { AuthProvider, useAuth } from '@/contexts/AuthContext';
import { authApi } from '@/services/authApi';
import type { AuthConfigResponse, AuthUser } from '@/services/authApi';
import { AuthRequestError } from '@/services/authRequest';
import {
    __resetAuthSessionCoordinatorForTests,
    clearBootstrapSession,
    setBootstrapSession,
} from '@/services/session/coordinator';
import {
    __resetExplicitLogoutSuppressionForTests,
    __setRefreshSessionHintForTests,
    clearRefreshSessionHint,
} from '@/services/session/sessionStorage';
import { syncAuthenticatedToken } from '@/services/session/coordinator';
import { __resetSessionStoreForTests, getSessionSnapshot } from '@/services/session/store';

const { getAuthConfigMock, syncPreferencesFromServerMock } = vi.hoisted(() => ({
    getAuthConfigMock: vi.fn(),
    syncPreferencesFromServerMock: vi.fn<(signal?: AbortSignal) => Promise<undefined>>(() => Promise.resolve(undefined)),
}));

vi.mock('@/services/authConfig', () => ({
    getAuthConfig: getAuthConfigMock,
    clearAuthConfigCache: vi.fn(),
}));

vi.mock('@/utils/userSettingsStorage', () => ({
    syncPreferencesFromServer: syncPreferencesFromServerMock,
    clearLocalSettings: vi.fn(),
}));

const authConfig: AuthConfigResponse = {
    auth_mode: 'hybrid_dev',
    demo_login_enabled: true,
    password_login_enabled: true,
    strict_capabilities: false,
    sso: {
        enabled: false,
        provider: 'entra',
        scopes: [],
    },
};

const user: AuthUser = {
    id: 123,
    email: 'test.user@riskhub.test',
    name: 'Test User',
    role: 'employee',
    role_display_name: 'Employee',
    permissions: [],
    effective_permissions: ['risks:read'],
    access_scope: 'department',
    scope_label: 'dept',
};

function AuthProbe() {
    const { isAuthenticated, isLoading } = useAuth();

    return (
        <div>
            <div data-testid="authenticated">{isAuthenticated ? 'yes' : 'no'}</div>
            <div data-testid="loading">{isLoading ? 'loading' : 'ready'}</div>
        </div>
    );
}

function ProtectedProbe() {
    return (
        <MemoryRouter initialEntries={['/protected']}>
            <Routes>
                <Route
                    path="/protected"
                    element={(
                        <ProtectedRoute>
                            <div>Protected content</div>
                        </ProtectedRoute>
                    )}
                />
                <Route path="/login" element={<div>Login page</div>} />
            </Routes>
        </MemoryRouter>
    );
}

describe('AuthProvider config bootstrap', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        __resetAuthSessionCoordinatorForTests();
        __resetSessionStoreForTests();
        clearBootstrapSession();
        clearRefreshSessionHint();
        __resetExplicitLogoutSuppressionForTests();
    });

    afterEach(() => {
        vi.restoreAllMocks();
        vi.clearAllMocks();
        __resetAuthSessionCoordinatorForTests();
        __resetSessionStoreForTests();
        clearBootstrapSession();
        clearRefreshSessionHint();
        __resetExplicitLogoutSuppressionForTests();
    });

    it('loads auth config during initial session bootstrap', async () => {
        getAuthConfigMock.mockResolvedValue(authConfig);
        act(() => {
            setBootstrapSession({ token: 'session-token', user });
        });

        render(
            <AuthProvider>
                <AuthProbe />
            </AuthProvider>,
        );

        await waitFor(() => expect(getAuthConfigMock).toHaveBeenCalledTimes(1));
        await waitFor(() => expect(screen.getByTestId('authenticated')).toHaveTextContent('yes'));
    });

    it('starts config and session concurrently but keeps protected content blocked until config settles', async () => {
        let resolveConfig: (config: AuthConfigResponse) => void = () => undefined;
        getAuthConfigMock.mockImplementation(
            () => new Promise<AuthConfigResponse>((resolve) => {
                resolveConfig = resolve;
            }),
        );
        act(() => {
            syncAuthenticatedToken('session-token');
        });
        vi.spyOn(authApi, 'getCurrentUser').mockResolvedValue(user);

        render(
            <AuthProvider>
                <ProtectedProbe />
            </AuthProvider>,
        );

        await waitFor(() => expect(getAuthConfigMock).toHaveBeenCalledTimes(1));
        await waitFor(() => expect(authApi.getCurrentUser).toHaveBeenCalledWith('session-token'));
        expect(screen.queryByText('Protected content')).not.toBeInTheDocument();
        expect(screen.getByText(/loading/i)).toBeInTheDocument();

        await act(() => {
            resolveConfig(authConfig);
            return Promise.resolve();
        });
        await waitFor(() => expect(screen.getByText('Protected content')).toBeInTheDocument());
    });

    it('keeps a refresh-hint session behind the config gate and fails closed when config rejects', async () => {
        let rejectConfig: (error: unknown) => void = () => undefined;
        getAuthConfigMock.mockImplementation(
            () => new Promise<AuthConfigResponse>((_resolve, reject) => {
                rejectConfig = reject;
            }),
        );
        __setRefreshSessionHintForTests();
        act(() => {
            __resetSessionStoreForTests();
        });
        vi.spyOn(authApi, 'refresh').mockResolvedValue({
            access_token: 'refreshed-token',
            token_type: 'bearer',
            user,
        });

        render(
            <AuthProvider>
                <ProtectedProbe />
            </AuthProvider>,
        );

        await waitFor(() => expect(authApi.refresh).toHaveBeenCalledTimes(1));
        await waitFor(() => expect(getSessionSnapshot().user).toEqual(user));
        expect(screen.queryByText('Protected content')).not.toBeInTheDocument();
        expect(screen.getByText(/loading/i)).toBeInTheDocument();

        await act(() => {
            rejectConfig(new AuthRequestError({
                code: 'AUTH_SERVICE_UNAVAILABLE',
                message: 'config unavailable',
            }));
            return Promise.resolve();
        });

        await waitFor(() => expect(screen.getByText('Login page')).toBeInTheDocument());
        expect(screen.queryByText('Protected content')).not.toBeInTheDocument();
        expect(getSessionSnapshot().user).toBeNull();
    });

    it('fails closed without exposing protected content when auth config is unavailable', async () => {
        getAuthConfigMock.mockRejectedValue(new AuthRequestError({
            code: 'AUTH_SERVICE_UNAVAILABLE',
            message: 'config unavailable',
        }));
        act(() => {
            setBootstrapSession({ token: 'session-token', user });
        });

        render(
            <AuthProvider>
                <ProtectedProbe />
            </AuthProvider>,
        );

        await waitFor(() => expect(getAuthConfigMock).toHaveBeenCalledTimes(1));
        await waitFor(() => expect(screen.getByText('Login page')).toBeInTheDocument());
        expect(screen.queryByText('Protected content')).not.toBeInTheDocument();
    });

    it('hydrates preferences once without aborting on interactive login and skips re-hydration on mid-session token rotation', async () => {
        getAuthConfigMock.mockResolvedValue(authConfig);
        vi.spyOn(authApi, 'login').mockResolvedValue({
            access_token: 'interactive-token-1',
            token_type: 'bearer',
            user,
        });
        vi.spyOn(authApi, 'refresh').mockResolvedValue({
            access_token: 'rotated-token-2',
            token_type: 'bearer',
            user,
        });
        vi.spyOn(authApi, 'logout').mockResolvedValue(undefined);

        const observedSignals: Array<AbortSignal | undefined> = [];
        let resolveFirstPreferences!: (value: undefined) => void;
        const firstPreferencesPending = new Promise<undefined>((resolve) => {
            resolveFirstPreferences = resolve;
        });
        syncPreferencesFromServerMock.mockImplementation((signal?: AbortSignal) => {
            observedSignals.push(signal);
            return observedSignals.length === 1 ? firstPreferencesPending : Promise.resolve(undefined);
        });

        let authControls!: ReturnType<typeof useAuth>;
        function LoginHarness() {
            const auth = useAuth();
            authControls = auth;
            return (
                <div>
                    <div data-testid="authenticated">{auth.isAuthenticated ? 'yes' : 'no'}</div>
                    <div data-testid="prefs-hydrated">{auth.isPreferencesHydrated ? 'yes' : 'no'}</div>
                </div>
            );
        }

        render(
            <AuthProvider>
                <LoginHarness />
            </AuthProvider>,
        );

        await waitFor(() => expect(screen.getByTestId('authenticated')).toHaveTextContent('no'));
        expect(syncPreferencesFromServerMock).not.toHaveBeenCalled();

        await act(async () => {
            await authControls.login('test.user@riskhub.test', 'secret');
        });
        await waitFor(() => expect(screen.getByTestId('authenticated')).toHaveTextContent('yes'));
        expect(syncPreferencesFromServerMock).toHaveBeenCalledTimes(1);
        expect(observedSignals[0]?.aborted).toBe(false);

        await act(async () => {
            resolveFirstPreferences(undefined);
            await firstPreferencesPending;
        });
        await waitFor(() => expect(screen.getByTestId('prefs-hydrated')).toHaveTextContent('yes'));

        // Mid-session silent access-token rotation for the same session must not re-hydrate preferences.
        const { trySilentSessionRefresh } = await import('@/services/session/coordinator');
        await act(async () => {
            await trySilentSessionRefresh();
        });
        await waitFor(() => expect(getSessionSnapshot().token).toBe('rotated-token-2'));
        expect(syncPreferencesFromServerMock).toHaveBeenCalledTimes(1);
        expect(screen.getByTestId('prefs-hydrated')).toHaveTextContent('yes');

        // Logging out and logging in again starts a new session and hydrates preferences once more.
        await act(async () => {
            await authControls.logout();
        });
        await waitFor(() => expect(screen.getByTestId('authenticated')).toHaveTextContent('no'));
        await act(async () => {
            await authControls.login('test.user@riskhub.test', 'secret');
        });
        await waitFor(() => expect(screen.getByTestId('authenticated')).toHaveTextContent('yes'));
        expect(syncPreferencesFromServerMock).toHaveBeenCalledTimes(2);
    });

    it('hydrates preferences once without aborting during a cold reload refresh session bootstrap', async () => {
        getAuthConfigMock.mockResolvedValue(authConfig);
        __setRefreshSessionHintForTests();
        act(() => {
            __resetSessionStoreForTests();
        });
        vi.spyOn(authApi, 'refresh').mockResolvedValue({
            access_token: 'cold-refreshed-token',
            token_type: 'bearer',
            user,
        });
        const observedSignals: Array<AbortSignal | undefined> = [];
        syncPreferencesFromServerMock.mockImplementation((signal?: AbortSignal) => {
            observedSignals.push(signal);
            return Promise.resolve(undefined);
        });

        render(
            <AuthProvider>
                <AuthProbe />
            </AuthProvider>,
        );

        await waitFor(() => expect(screen.getByTestId('authenticated')).toHaveTextContent('yes'));
        await waitFor(() => expect(syncPreferencesFromServerMock).toHaveBeenCalledTimes(1));
        expect(observedSignals[0]?.aborted).toBe(false);
    });

    it('does not overwrite a completed login when an earlier anonymous bootstrap settles late', async () => {
        let resolveConfig: (config: AuthConfigResponse) => void = () => undefined;
        getAuthConfigMock.mockImplementation(
            () => new Promise<AuthConfigResponse>((resolve) => {
                resolveConfig = resolve;
            }),
        );

        render(
            <AuthProvider>
                <AuthProbe />
            </AuthProvider>,
        );

        await waitFor(() => expect(getAuthConfigMock).toHaveBeenCalledTimes(1));

        // Login finishes while the initial anonymous bootstrap config request is still pending.
        act(() => {
            setBootstrapSession({ token: 'completed-login-token', user });
        });

        await act(async () => {
            resolveConfig(authConfig);
            await Promise.resolve();
        });

        await waitFor(() => expect(screen.getByTestId('authenticated')).toHaveTextContent('yes'));
        expect(getSessionSnapshot().token).toBe('completed-login-token');
        expect(getSessionSnapshot().user?.id).toBe(user.id);
    });

    it('skips silent /auth/refresh probing while mounted on /auth/sso/callback', async () => {
        window.history.replaceState(null, '', '/auth/sso/callback');
        __setRefreshSessionHintForTests();
        getAuthConfigMock.mockResolvedValue(authConfig);
        const refreshSpy = vi.spyOn(authApi, 'refresh').mockResolvedValue({
            access_token: 'should-not-refresh',
            token_type: 'bearer',
            user,
        });

        try {
            render(
                <AuthProvider>
                    <AuthProbe />
                </AuthProvider>,
            );

            await waitFor(() => expect(getAuthConfigMock).toHaveBeenCalledTimes(1));
            await waitFor(() => expect(screen.getByTestId('loading')).toHaveTextContent('ready'));
            expect(refreshSpy).not.toHaveBeenCalled();
        } finally {
            window.history.replaceState(null, '', '/');
        }
    });
});
