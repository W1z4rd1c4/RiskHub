import type * as AuthConfigModule from '@/services/authConfig';
import type * as UserSettingsStorage from '@/utils/userSettingsStorage';
import { afterAll, afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClientProvider } from '@tanstack/react-query';
import { http, HttpResponse } from 'msw';

import { AuthProviderWithReady, waitForAuthBootstrapReady } from '@test/authBootstrap';
import { server } from '@test/mocks/server';
import { createTestQueryClient } from '@test/queryClient';
import { clearAccessToken, setAccessToken } from '@test/accessTokenStoreHarness';
import {
    __resetAuthSessionCoordinatorForTests,
    clearBootstrapSession,
} from '@/services/session/coordinator';
import {
    __resetExplicitLogoutSuppressionForTests,
    clearRefreshSessionHint,
} from '@/services/session/sessionStorage';
import { DashboardFilterProvider } from '@/contexts/DashboardFilterContext';
import { UserLifecycleRouteGuard, UsersRouteGuard } from '@/authz/BusinessRouteGuards';
import { UsersPage } from '@/pages/UsersPage';
import { UserNewPage } from '@/pages/UserNewPage';

const mockGetAuthConfig = vi.hoisted(() => vi.fn());

vi.mock('@/utils/userSettingsStorage', async () => {
    const actual = await vi.importActual<typeof UserSettingsStorage>('@/utils/userSettingsStorage');
    return {
        ...actual,
        syncPreferencesFromServer: vi.fn(() => Promise.resolve(undefined)),
        clearLocalSettings: vi.fn(),
    };
});

vi.mock('@/services/authConfig', async (importOriginal) => {
    const actual = await importOriginal<typeof AuthConfigModule>();
    return {
        ...actual,
        getAuthConfig: mockGetAuthConfig,
    };
});

type AuthMeUser = {
    id: number;
    email: string;
    name: string;
    role: string;
    role_display_name: string;
    permissions: string[];
    effective_permissions: string[];
    access_scope: 'global' | 'department' | 'manager';
    scope_label: string;
    department_id?: number;
    department_name?: string;
};

const makeUser = (overrides: Partial<AuthMeUser>): AuthMeUser => ({
    id: 123,
    email: 'test.user@riskhub.test',
    name: 'Test User',
    role: 'employee',
    role_display_name: 'Employee',
    permissions: [],
    effective_permissions: [],
    access_scope: 'department',
    scope_label: 'dept',
    ...overrides,
});

async function renderUsersRoute(route = '/users') {
    const queryClient = createTestQueryClient();

    render(
        <QueryClientProvider client={queryClient}>
            <MemoryRouter initialEntries={[route]}>
                <AuthProviderWithReady>
                    <DashboardFilterProvider>
                        <Routes>
                            <Route path="/" element={<div>Home route</div>} />
                            <Route
                                path="/users"
                                element={
                                    <UsersRouteGuard>
                                        <UsersPage />
                                    </UsersRouteGuard>
                                }
                            />
                        </Routes>
                    </DashboardFilterProvider>
                </AuthProviderWithReady>
            </MemoryRouter>
        </QueryClientProvider>
    );

    await waitForAuthBootstrapReady();
}

async function renderUserNewRoute(route = '/users/new') {
    const queryClient = createTestQueryClient();

    render(
        <QueryClientProvider client={queryClient}>
            <MemoryRouter initialEntries={[route]}>
                <AuthProviderWithReady>
                    <Routes>
                        <Route path="/" element={<div>Home route</div>} />
                        <Route
                            path="/users/new"
                            element={
                                <UserLifecycleRouteGuard>
                                    <UserNewPage />
                                </UserLifecycleRouteGuard>
                            }
                        />
                    </Routes>
                </AuthProviderWithReady>
            </MemoryRouter>
        </QueryClientProvider>
    );

    await waitForAuthBootstrapReady();
}

describe('users route guards', () => {
    beforeEach(() => {
        __resetAuthSessionCoordinatorForTests();
        clearBootstrapSession();
        clearRefreshSessionHint();
        __resetExplicitLogoutSuppressionForTests();
        setAccessToken('test-token');
        mockGetAuthConfig.mockReset();
        mockGetAuthConfig.mockResolvedValue({
            auth_mode: 'password',
            demo_login_enabled: true,
            password_login_enabled: true,
            sso: {
                enabled: false,
                provider: 'entra',
                tenant_id: null,
                client_id: null,
                authority: null,
                scopes: ['openid', 'profile', 'email'],
            },
            sso_error: null,
        });
    });

    afterEach(() => {
        clearAccessToken();
        clearBootstrapSession();
        clearRefreshSessionHint();
        __resetExplicitLogoutSuppressionForTests();
        __resetAuthSessionCoordinatorForTests();
        mockGetAuthConfig.mockReset();
    });

    afterAll(() => {
        vi.clearAllMocks();
        vi.restoreAllMocks();
    });

    it('renders generic denial for /users before UsersPage mounts while auth config bootstraps', async () => {
        server.use(
            http.get('*/api/v1/auth/me', () =>
                HttpResponse.json(
                    makeUser({
                        role: 'employee',
                        role_display_name: 'Employee',
                        access_scope: 'department',
                        effective_permissions: [],
                    })
                )
            )
        );

        await renderUsersRoute();

        await waitFor(() => {
            expect(screen.getByRole('heading', { name: 'Access Denied' })).toBeInTheDocument();
            expect(screen.getByText('Access denied.')).toBeInTheDocument();
        });
        expect(mockGetAuthConfig).toHaveBeenCalledTimes(1);
    });

    it('renders generic denial for /users/new before UserNewPage mounts while auth config bootstraps', async () => {
        server.use(
            http.get('*/api/v1/auth/me', () =>
                HttpResponse.json(
                    makeUser({
                        role: 'risk_manager',
                        role_display_name: 'Risk Manager',
                        access_scope: 'global',
                        effective_permissions: ['users:read'],
                    })
                )
            )
        );

        await renderUserNewRoute();

        await waitFor(() => {
            expect(screen.getByRole('heading', { name: 'Access Denied' })).toBeInTheDocument();
            expect(screen.getByText('Access denied.')).toBeInTheDocument();
        });
        expect(mockGetAuthConfig).toHaveBeenCalledTimes(1);
    });
});
