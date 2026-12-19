import { spawnSync } from 'node:child_process';
import path from 'node:path';
import { StrictMode, type ReactElement } from 'react';
import type { AccountInfo, AuthenticationResult } from '@azure/msal-browser';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { I18nextProvider } from 'react-i18next';
import { MemoryRouter, Route, RouterProvider, Routes, createMemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const {
    PublicClientApplicationMock,
    msalAppMock,
} = vi.hoisted(() => ({
    PublicClientApplicationMock: vi.fn(function PublicClientApplication() {}),
    msalAppMock: {
        initialize: vi.fn<() => Promise<void>>(() => Promise.resolve()),
        loginRedirect: vi.fn<() => Promise<void>>(() => Promise.resolve()),
        logoutRedirect: vi.fn<() => Promise<void>>(() => Promise.resolve()),
        handleRedirectPromise: vi.fn<() => Promise<AuthenticationResult | null>>(() => Promise.resolve(null)),
        getActiveAccount: vi.fn<() => AccountInfo | null>(() => null),
        getAllAccounts: vi.fn<() => AccountInfo[]>(() => []),
        setActiveAccount: vi.fn(),
    },
}));

vi.mock('@azure/msal-browser', () => ({
    PublicClientApplication: PublicClientApplicationMock,
}));

import { RiskDrilldownModal } from '@/components/dashboard/RiskDrilldownModal';
import { useQuarterlyComparisonData } from '@/components/dashboard/useQuarterlyComparisonData';
import { ResolveOrphanModal } from '@/components/governance/ResolveOrphanModal';
import { KRIFormContainer } from '@/components/kri-form/KRIFormContainer';
import { useKriLookups } from '@/components/kri-form/useKriLookups';
import { KRIHistoryEditModal } from '@/components/kri/KRIHistoryEditModal';
import { KRIValueModal } from '@/components/kri/KRIValueModal';
import { KRIVendorSelector } from '@/components/kri/KRIVendorSelector';
import { useKriModalState } from '@/components/kri/useKriModalState';
import {
    useRiskQuestionnaireFilters,
    useRiskQuestionnaireRisks,
} from '@/components/riskhub/riskQuestionnairePanelState';
import { useRiskQuestionnairesTabData } from '@/components/risks/useRiskQuestionnairesTabData';
import { NotificationSettings } from '@/components/settings/NotificationSettings';
import { AuthProvider, useAuth } from '@/contexts/AuthContext';
import { DashboardFilterProvider } from '@/contexts/DashboardFilterContext';
import { FeedbackProvider } from '@/contexts/FeedbackContext';
import { hasPermission } from '@/hooks/useUsersPageFilters';
import i18n from '@/i18n';
import csSettings from '@/i18n/locales/cs/settings.json';
import enSettings from '@/i18n/locales/en/settings.json';
import { buildIssueExportFilters } from '@/pages/issues/issuesPagePresentation';
import { useIssuesPageState } from '@/pages/issues/useIssuesPageState';
import NativeSecurityPage from '@/pages/native/NativeSecurityPage';
import SsoCallbackPage from '@/pages/SsoCallbackPage';
import { notificationPreferencesSchema } from '@/services/api/schemas/workflow';
import { ApiClientError } from '@/services/apiClient';
import { authApi, type AuthUser, type TokenResponse } from '@/services/authApi';
import { clearAuthConfigCache } from '@/services/authConfig';
import { controlApi } from '@/services/controlApi';
import { dashboardApi, type DashboardQuarterlyComparison } from '@/services/dashboardApi';
import { departmentApi } from '@/services/departmentApi';
import { entraAuth } from '@/services/entraAuth';
import { issuesApi } from '@/services/issuesApi';
import { kriApi } from '@/services/kriApi';
import { lookupApi } from '@/services/lookupApi';
import { nativeAdminApi } from '@/services/nativeAdminApi';
import { nativeAuthApi, NativeAuthError } from '@/services/nativeAuthApi';
import { notificationsApi } from '@/services/notificationsApi';
import { preferencesApi } from '@/services/preferencesApi';
import { reportApi } from '@/services/reportApi';
import { riskApi } from '@/services/riskApi';
import { riskHubApi } from '@/services/riskHubApi';
import { riskQuestionnairesApi } from '@/services/riskQuestionnairesApi';
import {
    __resetAuthSessionCoordinatorForTests,
    __resetExplicitLogoutSuppressionForTests,
    __resetSessionStoreForTests,
    __resetSilentSessionRefreshForTests,
    applyAuthenticatedSession,
    applyBootstrappedSession,
    bootstrapAuthSession,
    clearRefreshSessionHint,
    getSessionSnapshot,
    syncAuthenticatedToken,
} from '@/services/session';
import { userApi } from '@/services/userApi';
import { vendorApi } from '@/services/vendorApi';
import type { KeyRiskIndicator, KRIHistoryEntry } from '@/types/kri';
import type { NotificationPreferences } from '@/types/notification';
import type { OrphanedItem } from '@/types/orphanedItem';
import type { RiskSummary } from '@/types/risk';
import { mockAuthUser } from '@test/mocks/handlers';
import { server } from '@test/mocks/server';

function deferred<T>() {
    let resolve!: (value: T) => void;
    let reject!: (reason?: unknown) => void;
    const promise = new Promise<T>((res, rej) => {
        resolve = res;
        reject = rej;
    });
    return { promise, resolve, reject };
}

function makeKri(overrides: Partial<KeyRiskIndicator> = {}): KeyRiskIndicator {
    return {
        id: 17,
        risk_id: 5,
        metric_name: 'Loss Ratio',
        description: 'Measures loss ratio drift',
        current_value: 10,
        lower_limit: 5,
        upper_limit: 20,
        unit: '%',
        breach_status: 'within',
        last_updated: '2026-04-01T00:00:00Z',
        created_at: '2026-04-01T00:00:00Z',
        frequency: 'quarterly',
        reporting_owner_id: null,
        linked_vendors: [{ id: 10, name: 'Selected Vendor' }],
        ...overrides,
    };
}

function makeRiskSummary(id: number, name: string): RiskSummary {
    return {
        id,
        risk_id_code: `R-${id}`,
        name,
        process: 'Claims',
        risk_type: 'operational',
        category: 'Operational',
        description: `Description for ${name}`,
        gross_score: 16,
        gross_probability: 4,
        gross_impact: 4,
        net_score: 6,
        status: 'active',
        is_priority: false,
        is_archived: false,
        department_id: 1,
        department_name: 'Operations',
    };
}

function makeTokenResponse(id: number, token: string): TokenResponse {
    const meCapabilities: NonNullable<AuthUser['me_capabilities']> = {
        identity: {
            can_manage_own_credentials: true,
            can_invite_users: true,
            can_check_directory_users: false,
            can_import_directory_users: false,
        },
        can_view_user_directory: false,
        can_view_access_users: false,
        can_view_department_access_users: false,
        can_view_users_route: false,
        can_view_approvals: false,
        can_manage_access: false,
        can_view_department_access: false,
        can_view_admin_console: false,
        can_view_riskhub: false,
        can_view_governance: false,
        can_view_activity_log: false,
        can_view_committee: false,
        can_view_users_page: false,
        is_second_line: false,
        can_read_risks: true,
        can_read_controls: true,
        can_read_vendors: true,
        can_read_departments: true,
        resource_permissions: {},
    };
    return {
        access_token: token,
        token_type: 'bearer',
        user: {
            ...mockAuthUser,
            id,
            email: `user-${id}@example.test`,
            name: `User ${id}`,
            access_scope: 'global',
            me_capabilities: meCapabilities,
        },
    };
}

function makeNotificationPreferences(
    overrides: Partial<NotificationPreferences> = {},
): NotificationPreferences {
    return {
        approval_pending: true,
        approval_resolved: true,
        approval_cancelled: true,
        governed_approval_action_required: true,
        governed_approval_request_updates: true,
        kri_due_soon: true,
        kri_due_tomorrow: true,
        kri_overdue: true,
        kri_near_breach: true,
        kri_breach_detected: true,
        questionnaire_sent: true,
        questionnaire_due_soon: true,
        questionnaire_overdue: true,
        questionnaire_submitted: true,
        questionnaire_clarification_requested: true,
        issue_assigned: true,
        issue_due_soon: true,
        issue_overdue: true,
        issue_exception_requested: true,
        issue_exception_approved: true,
        ...overrides,
    };
}

function makeOrphan(overrides: Partial<OrphanedItem> = {}): OrphanedItem {
    return {
        id: 501,
        item_type: 'process',
        item_id: 77,
        item_name: 'Core Claims Process',
        item_description: null,
        item_identifier: 'PROC-77',
        department_name: 'Operations',
        previous_owner_name: 'Former Owner',
        previous_owner_email: 'former@example.test',
        orphaned_at: '2026-04-01T00:00:00Z',
        status: 'pending',
        request_reason_required: false,
        capabilities: {
            can_resolve: true,
            can_view_detail: true,
            requires_department: true,
            requires_owner: true,
            requires_risk: false,
        },
        ...overrides,
    };
}

function makeQuarterlyData(newRisks: number): DashboardQuarterlyComparison {
    return {
        this_quarter: { new_risks: newRisks },
        last_quarter: { new_risks: 1 },
        changes: {
            new_risks: { absolute: newRisks - 1, percentage: 100, direction: 'up' },
        },
        period: {
            this_start: '2026-04-01T00:00:00Z',
            this_end: '2026-04-20T00:00:00Z',
            last_start: '2026-01-01T00:00:00Z',
            last_end: '2026-01-20T00:00:00Z',
            window_type: 'equal_elapsed',
        },
        metric_observations: {
            new_risks: {
                metric_type: 'flow',
                current: { source: 'live', start: '2026-04-01T00:00:00Z', end: '2026-04-20T00:00:00Z' },
                compare: { source: 'live', start: '2026-01-01T00:00:00Z', end: '2026-01-20T00:00:00Z' },
            },
        },
    };
}

function renderWithRouter(ui: ReactElement) {
    const router = createMemoryRouter([{ path: '/', element: <FeedbackProvider>{ui}</FeedbackProvider> }]);
    return render(<RouterProvider router={router} />);
}

beforeEach(() => {
    PublicClientApplicationMock.mockClear();
    PublicClientApplicationMock.mockImplementation(function PublicClientApplication() {
        return msalAppMock;
    });
    msalAppMock.initialize.mockReset().mockResolvedValue(undefined);
    msalAppMock.loginRedirect.mockReset().mockResolvedValue(undefined);
    msalAppMock.logoutRedirect.mockReset().mockResolvedValue(undefined);
    msalAppMock.handleRedirectPromise.mockReset().mockResolvedValue(null);
    msalAppMock.getActiveAccount.mockReset().mockReturnValue(null);
    msalAppMock.getAllAccounts.mockReset().mockReturnValue([]);
    msalAppMock.setActiveAccount.mockReset();
});

afterEach(async () => {
    cleanup();
    vi.useRealTimers();
    vi.restoreAllMocks();
    clearAuthConfigCache();
    clearRefreshSessionHint();
    __resetExplicitLogoutSuppressionForTests();
    __resetSilentSessionRefreshForTests();
    __resetAuthSessionCoordinatorForTests();
    __resetSessionStoreForTests();
    entraAuth.__resetForTests();
    await act(async () => {
        await i18n.changeLanguage('en');
    });
});

describe('Wave 3 Track A audit remediations (C-A6-01..12)', () => {
    describe('C-A6-01: KRI vendor selection keeps only selectedVendorIds as chips', () => {
        it('does not merge unselected fetched vendors into selectedVendorOptions in useKriModalState', async () => {
            vi.spyOn(lookupApi, 'getRiskOwners').mockResolvedValue([]);
            vi.spyOn(vendorApi, 'getVendors').mockResolvedValue({
                items: [
                    { id: 10, name: 'Selected Vendor', is_archived: false } as never,
                    { id: 20, name: 'Unselected Vendor A', is_archived: false } as never,
                    { id: 30, name: 'Unselected Vendor B', is_archived: false } as never,
                ],
                total: 3,
                offset: 0,
                limit: 25,
            });

            const initialKri = makeKri({ linked_vendors: [{ id: 10, name: 'Selected Vendor' }] });
            const onClose = vi.fn();
            const onSave = vi.fn();
            const { result } = renderHook(() => useKriModalState({
                isOpen: true,
                kri: initialKri,
                onClose,
                onSave,
            }));

            await waitFor(() => expect(result.current.vendorOptions).toHaveLength(3));
            expect(result.current.selectedVendorIds).toEqual([10]);
            expect(result.current.selectedVendorOptions.map((vendor) => vendor.id)).toEqual([10]);
        });

        it('defensively filters selected chips in KRIVendorSelector and removes explicitly on chip X click', () => {
            const onChange = vi.fn();
            render(
                <KRIVendorSelector
                    vendors={[
                        { id: 10, name: 'Selected Vendor' },
                        { id: 20, name: 'Unselected Vendor' },
                    ]}
                    selectedVendorIds={[10]}
                    selectedVendorOptions={[
                        { id: 10, name: 'Selected Vendor' },
                        { id: 20, name: 'Unselected Vendor' },
                    ]}
                    onChange={onChange}
                    search=""
                    onSearchChange={vi.fn()}
                />,
            );

            expect(screen.queryByRole('button', { name: /Unselected Vendor/i })).not.toBeInTheDocument();
            const removeChip = screen.getByRole('button', { name: /Selected Vendor/i });
            fireEvent.click(removeChip);
            expect(onChange).toHaveBeenCalledWith([]);
        });

        it('keeps unselected fetched vendors out of selected chips in KRIFormContainer', async () => {
            vi.spyOn(riskApi, 'getRisks').mockResolvedValue({
                items: [makeRiskSummary(1, 'Operational Risk')],
                total: 1,
                offset: 0,
                limit: 50,
            });
            vi.spyOn(lookupApi, 'getRiskOwners').mockResolvedValue([]);
            vi.spyOn(vendorApi, 'getVendors').mockResolvedValue({
                items: [
                    { id: 10, name: 'Vendor Alpha', is_archived: false } as never,
                    { id: 20, name: 'Vendor Beta', is_archived: false } as never,
                ],
                total: 2,
                offset: 0,
                limit: 25,
            });

            renderWithRouter(<KRIFormContainer />);
            await screen.findByText('Operational Risk');
            fireEvent.click(screen.getByRole('button', { name: /Operational Risk/i }));
            fireEvent.click(screen.getByRole('button', { name: /Next|Další/i }));

            await screen.findByRole('checkbox', { name: /Vendor Beta/i });
            expect(screen.queryByRole('button', { name: /Remove Vendor Alpha|Odebrat Vendor Alpha/i })).not.toBeInTheDocument();
            expect(screen.queryByRole('button', { name: /Remove Vendor Beta|Odebrat Vendor Beta/i })).not.toBeInTheDocument();
        });
    });

    describe('C-A6-02: Native API 401 silent refresh recovery & session_expired handling', () => {
        it('recovers once via trySilentSessionRefresh on pre-handler 401 for nativeIdentityGet and nativeIdentityPost', async () => {
            applyAuthenticatedSession(makeTokenResponse(11, 'expired-token'));
            let accountCalls = 0;
            let inviteCalls = 0;
            let refreshCalls = 0;

            server.use(
                http.get('*/api/v1/auth/csrf', () => new HttpResponse(null, {
                    status: 204,
                    headers: { 'X-CSRF-Token': 'csrf-1' },
                })),
                http.post('*/api/v1/auth/refresh', () => {
                    refreshCalls += 1;
                    return HttpResponse.json(makeTokenResponse(11, 'fresh-token'));
                }),
                http.get('*/api/v1/auth/local/account', ({ request }) => {
                    accountCalls += 1;
                    if (request.headers.get('authorization') === 'Bearer expired-token') {
                        return HttpResponse.json({ detail: 'Invalid token' }, { status: 401 });
                    }
                    expect(request.headers.get('authorization')).toBe('Bearer fresh-token');
                    return HttpResponse.json({ mfa_enabled: false, factor_required: false, mfa_policy: 'optional' });
                }),
                http.post('*/api/v1/users/invitations', ({ request }) => {
                    inviteCalls += 1;
                    if (request.headers.get('authorization') === 'Bearer stale-token-2') {
                        return HttpResponse.json({ detail: 'Invalid token' }, { status: 401 });
                    }
                    expect(request.headers.get('authorization')).toBe('Bearer fresh-token');
                    return HttpResponse.json(
                        { user_id: 99, enrollment_state: 'invited', delivery_status: 'sent' },
                        { status: 202 },
                    );
                }),
            );

            await expect(nativeAuthApi.account('expired-token')).resolves.toEqual({
                mfa_enabled: false,
                factor_required: false,
                mfa_policy: 'optional',
            });
            expect(accountCalls).toBe(2);
            expect(refreshCalls).toBe(1);

            await expect(nativeAdminApi.invite(
                { name: 'Ada', email: 'ada@example.test', role_id: 2, department_id: null, manager_id: null },
                { token: 'stale-token-2' },
            )).resolves.toEqual({ user_id: 99, enrollment_state: 'invited', delivery_status: 'sent' });
            expect(inviteCalls).toBe(2);
        });

        it('never retries handler-level 401 LOCAL_AUTH_INVALID, 5xx, or lost network responses and classifies unrecoverable 401 as expired', async () => {
            applyAuthenticatedSession(makeTokenResponse(12, 'valid-token'));
            let recentAuthCalls = 0;
            let resetCalls = 0;
            let networkCalls = 0;
            let refreshCalls = 0;

            server.use(
                http.get('*/api/v1/auth/csrf', () => new HttpResponse(null, {
                    status: 204,
                    headers: { 'X-CSRF-Token': 'csrf-2' },
                })),
                http.post('*/api/v1/auth/refresh', () => {
                    refreshCalls += 1;
                    return HttpResponse.json({ detail: 'Refresh expired' }, { status: 401 });
                }),
                http.post('*/api/v1/auth/local/recent-auth', () => {
                    recentAuthCalls += 1;
                    return HttpResponse.json(
                        { detail: { code: 'LOCAL_AUTH_INVALID', message: 'Invalid or expired authentication proof' } },
                        { status: 401 },
                    );
                }),
                http.post('*/api/v1/users/42/password-reset', () => {
                    resetCalls += 1;
                    return HttpResponse.json({ detail: 'Server error' }, { status: 503 });
                }),
                http.post('*/api/v1/users/43/password-reset', () => {
                    networkCalls += 1;
                    return HttpResponse.error();
                }),
                http.get('*/api/v1/auth/local/account', () => (
                    HttpResponse.json({ detail: 'Invalid token' }, { status: 401 })
                )),
            );

            await expect(nativeAuthApi.recentAuth({
                password: 'wrong-password',
                operation: 'password_change',
                target_user_id: 12,
                intended_password: 'A strong unique passphrase 123',
            }, { token: 'valid-token' })).rejects.toEqual(new NativeAuthError('invalid'));
            expect(recentAuthCalls).toBe(1);
            expect(refreshCalls).toBe(0);
            expect(getSessionSnapshot().token).toBe('valid-token');

            await expect(nativeAdminApi.reset(42, { reason: 'INC-1' }, { token: 'valid-token' }))
                .rejects.toEqual(new NativeAuthError('unavailable'));
            expect(resetCalls).toBe(1);

            await expect(nativeAdminApi.reset(43, { reason: 'INC-2' }, { token: 'valid-token' }))
                .rejects.toEqual(new NativeAuthError('uncertain'));
            expect(networkCalls).toBe(1);

            await expect(nativeAuthApi.account('valid-token'))
                .rejects.toEqual(new NativeAuthError('expired'));
            expect(refreshCalls).toBe(1);
            expect(getSessionSnapshot().token).toBeNull();
        });

        it('recovers on NativeSecurityPage Retry after transient 503 followed by expired-token silent refresh', async () => {
            applyAuthenticatedSession(makeTokenResponse(13, 'expired-sec-token'));
            let accountAttempts = 0;

            server.use(
                http.get('*/api/v1/auth/csrf', () => new HttpResponse(null, {
                    status: 204,
                    headers: { 'X-CSRF-Token': 'csrf-sec' },
                })),
                http.get('*/api/v1/auth/config', () => HttpResponse.json({
                    auth_mode: 'password',
                    demo_login_enabled: false,
                    password_login_enabled: true,
                    local_mfa_policy: 'optional',
                    strict_capabilities: true,
                    identity: {
                        mode: 'native',
                        external_directory: 'disabled',
                        local_enrollment_enabled: true,
                        password_reset_enabled: true,
                        factor_management_enabled: true,
                        recovery_method: 'governed_local',
                    },
                    sso: { enabled: false, provider: 'entra', scopes: [] },
                })),
                http.post('*/api/v1/auth/refresh', () => (
                    HttpResponse.json(makeTokenResponse(13, 'refreshed-sec-token'))
                )),
                http.get('*/api/v1/auth/local/account', ({ request }) => {
                    accountAttempts += 1;
                    if (accountAttempts === 1) {
                        return HttpResponse.json({ detail: 'Service unavailable' }, { status: 503 });
                    }
                    if (request.headers.get('authorization') === 'Bearer expired-sec-token') {
                        return HttpResponse.json({ detail: 'Invalid token' }, { status: 401 });
                    }
                    return HttpResponse.json({
                        mfa_enabled: false,
                        factor_required: false,
                        mfa_policy: 'optional',
                    });
                }),
            );

            render(
                <I18nextProvider i18n={i18n}>
                    <MemoryRouter initialEntries={['/auth/local/security']}>
                        <Routes>
                            <Route path="/auth/local/security" element={<NativeSecurityPage />} />
                            <Route path="/login" element={<div>Login</div>} />
                        </Routes>
                    </MemoryRouter>
                </I18nextProvider>,
            );

            const retryButton = await screen.findByRole('button', { name: /try again/i });
            fireEvent.click(retryButton);

            expect(await screen.findByLabelText(/new password/i)).toBeInTheDocument();
            expect(getSessionSnapshot().token).toBe('refreshed-sec-token');
        });
    });

    describe('C-A6-03: 409 open questionnaire conflict selects freshly refreshed open item', () => {
        it('handles ApiClientError 409 and selects the newly refreshed open questionnaire', async () => {
            const openQuestionnaire = {
                id: 88,
                risk_id: 10,
                assigned_to_user_id: 1,
                sent_by_user_id: 2,
                status: 'sent' as const,
                template_key: 'risk_owner_reassessment',
                template_version: 'v1',
                sent_at: '2026-08-01T00:00:00Z',
                due_at: '2026-09-01T00:00:00Z',
            };
            const listSpy = vi.spyOn(riskQuestionnairesApi, 'listForRisk')
                .mockResolvedValueOnce([])
                .mockResolvedValueOnce([openQuestionnaire]);
            vi.spyOn(riskQuestionnairesApi, 'sendForRisk').mockRejectedValueOnce(
                new ApiClientError({
                    status: 409,
                    code: 'CONFLICT',
                    messageKey: 'errorKeys.request_failed',
                    rawMessage: 'An open questionnaire already exists for this risk',
                }),
            );

            const { result } = renderHook(
                () => useRiskQuestionnairesTabData({ canSend: true, riskId: 10, t: (key: string) => key }),
                { wrapper: ({ children }) => <FeedbackProvider>{children}</FeedbackProvider> },
            );

            await waitFor(() => expect(listSpy).toHaveBeenCalledTimes(1));
            expect(result.current.openItem).toBeNull();

            await act(async () => {
                await result.current.handleSend();
            });

            expect(result.current.openExistsNotice).toBe('risks:questionnaires.send_open_exists');
            expect(result.current.selectedId).toBe(88);
            expect(result.current.errorKey).toBeNull();
        });
    });

    describe('C-A6-04: runBootstrapAuthSession preserves refreshed session when token!=null && user==null', () => {
        it('re-snapshots owner after silent refresh instead of discarding the refreshed session', async () => {
            syncAuthenticatedToken('expired-raw-token');
            const refreshed = makeTokenResponse(5, 'fresh-bootstrap-token');
            vi.spyOn(authApi, 'getCurrentUser').mockRejectedValueOnce(new Error('401 Unauthorized'));
            vi.spyOn(authApi, 'refresh').mockResolvedValueOnce(refreshed);

            const result = await bootstrapAuthSession();

            expect(result).toEqual({
                token: 'fresh-bootstrap-token',
                user: refreshed.user,
            });
            expect(getSessionSnapshot()).toMatchObject({
                token: 'fresh-bootstrap-token',
                user: { id: 5 },
                bootstrapStatus: 'authenticated',
            });
        });
    });

    describe('C-A6-05: SsoCallbackPage cancellation guards & entraAuth single-flight dedup', () => {
        it('deduplicates concurrent MSAL initialization and handleRedirect flights', async () => {
            server.use(
                http.get('*/api/v1/auth/config', () => HttpResponse.json({
                    auth_mode: 'microsoft_sso',
                    demo_login_enabled: false,
                    password_login_enabled: false,
                    sso: {
                        enabled: true,
                        provider: 'entra',
                        authority: 'https://login.microsoftonline.com/tenant-1',
                        client_id: 'client-1',
                        scopes: ['openid', 'profile', 'email'],
                    },
                })),
            );
            const initGate = deferred<void>();
            const redirectGate = deferred<AuthenticationResult | null>();
            msalAppMock.initialize.mockReturnValue(initGate.promise);
            msalAppMock.handleRedirectPromise.mockReturnValue(redirectGate.promise);

            const flight1 = entraAuth.handleRedirect();
            const flight2 = entraAuth.handleRedirect();
            expect(flight1).toBe(flight2);

            initGate.resolve();
            const authResult = { idToken: 'id-tok', state: 'st-1', account: null } as unknown as AuthenticationResult;
            redirectGate.resolve(authResult);

            await expect(Promise.all([flight1, flight2])).resolves.toEqual([authResult, authResult]);
            expect(PublicClientApplicationMock).toHaveBeenCalledTimes(1);
            expect(msalAppMock.initialize).toHaveBeenCalledTimes(1);
            expect(msalAppMock.handleRedirectPromise).toHaveBeenCalledTimes(1);
        });

        it('issues only one ssoExchange under StrictMode and ignores late resolution after unmount', async () => {
            const redirectGate = deferred<AuthenticationResult | null>();
            const exchangeGate = deferred<TokenResponse>();
            vi.spyOn(entraAuth, 'handleRedirect').mockReturnValue(redirectGate.promise);
            const exchangeSpy = vi.spyOn(authApi, 'ssoExchange').mockReturnValue(exchangeGate.promise);

            const { unmount } = render(
                <StrictMode>
                    <MemoryRouter initialEntries={['/auth/sso/callback']}>
                        <Routes>
                            <Route path="/auth/sso/callback" element={<SsoCallbackPage />} />
                            <Route path="/" element={<div>Home</div>} />
                            <Route path="/login" element={<div>Login</div>} />
                        </Routes>
                    </MemoryRouter>
                </StrictMode>,
            );

            redirectGate.resolve({ idToken: 'strict-id-token', state: 'strict-state' } as AuthenticationResult);
            await waitFor(() => expect(exchangeSpy).toHaveBeenCalledTimes(1));

            unmount();
            exchangeGate.resolve(makeTokenResponse(7, 'should-not-be-applied'));
            await Promise.resolve();
            expect(getSessionSnapshot().token).toBeNull();
        });

        it('clears msalInitInFlight and handleRedirectInFlight on rejection so subsequent retries succeed', async () => {
            server.use(
                http.get('*/api/v1/auth/config', () => HttpResponse.json({
                    auth_mode: 'microsoft_sso',
                    demo_login_enabled: false,
                    password_login_enabled: false,
                    sso: {
                        enabled: true,
                        provider: 'entra',
                        authority: 'https://login.microsoftonline.com/tenant-retry',
                        client_id: 'client-retry',
                        scopes: ['openid', 'profile', 'email'],
                    },
                })),
            );
            const authResult = { idToken: 'recovered-id-token', state: 'st-ok', account: null } as unknown as AuthenticationResult;
            msalAppMock.initialize
                .mockRejectedValueOnce(new Error('transient init failure'))
                .mockResolvedValue(undefined);
            msalAppMock.handleRedirectPromise
                .mockRejectedValueOnce(new Error('transient redirect failure'))
                .mockResolvedValueOnce(authResult);

            await expect(entraAuth.handleRedirect()).rejects.toThrow('transient init failure');
            await expect(entraAuth.handleRedirect()).rejects.toThrow('transient redirect failure');
            await expect(entraAuth.handleRedirect()).resolves.toEqual(authResult);

            expect(msalAppMock.initialize).toHaveBeenCalledTimes(2);
            expect(msalAppMock.handleRedirectPromise).toHaveBeenCalledTimes(2);
        });
    });

    describe('C-A6-06: Vite config excludes prod-login-preview.html from production builds', () => {
        it('omits prodLoginPreview input in production and staging builds and includes it in dev serve mode', () => {
            const evalScript = [
                "import { loadConfigFromFile } from 'vite';",
                "const prod = await loadConfigFromFile({ command: 'build', mode: 'production' }, './vite.config.ts');",
                "const staging = await loadConfigFromFile({ command: 'build', mode: 'staging' }, './vite.config.ts');",
                "const dev = await loadConfigFromFile({ command: 'serve', mode: 'development' }, './vite.config.ts');",
                'console.log(JSON.stringify({',
                '  prodInput: prod?.config.build?.rolldownOptions?.input ?? null,',
                '  stagingInput: staging?.config.build?.rolldownOptions?.input ?? null,',
                '  devInput: dev?.config.build?.rolldownOptions?.input ?? null,',
                '}));',
                'process.exit(0);',
            ].join('\n');

            const run = spawnSync(process.execPath, ['--input-type=module', '-e', evalScript], {
                cwd: path.resolve(import.meta.dirname, '../../../../frontend'),
                encoding: 'utf8',
                timeout: 15_000,
            });

            expect(run.status).toBe(0);
            const parsed = JSON.parse(run.stdout.trim()) as {
                prodInput: Record<string, string> | null;
                stagingInput: Record<string, string> | null;
                devInput: Record<string, string> | null;
            };

            expect(parsed.prodInput).not.toBeNull();
            expect(parsed.prodInput?.main).toMatch(/index\.html$/);
            expect(parsed.prodInput).not.toHaveProperty('prodLoginPreview');

            expect(parsed.stagingInput).not.toBeNull();
            expect(parsed.stagingInput?.main).toMatch(/index\.html$/);
            expect(parsed.stagingInput).not.toHaveProperty('prodLoginPreview');

            expect(parsed.devInput).not.toBeNull();
            expect(parsed.devInput?.main).toMatch(/index\.html$/);
            expect(parsed.devInput?.prodLoginPreview).toMatch(/prod-login-preview\.html$/);
        });
    });

    describe('C-A6-07: Evaluation CSV export honors Department and Owner filters on /issues', () => {
        it('forwards departmentId and ownerUserId through buildIssueExportFilters and exportIssueEvaluation', async () => {
            expect(buildIssueExportFilters({
                departmentId: 4,
                ownerUserId: 19,
                statusFilter: 'open',
                severityFilter: 'high',
                overdueOnly: true,
                excludeActiveExceptions: false,
            })).toEqual({
                departmentId: 4,
                ownerUserId: 19,
                status: 'open',
                severity: 'high',
                severityGroup: null,
                overdueOnly: true,
                excludeActiveExceptions: null,
            });

            const listIssuesSpy = vi.spyOn(issuesApi, 'list').mockResolvedValue({
                items: [],
                total: 0,
                offset: 0,
                limit: 20,
                facets: {},
            });
            const exportSpy = vi.spyOn(reportApi, 'exportIssues').mockResolvedValue(undefined);

            const query = new URLSearchParams({
                filters: JSON.stringify({ department_id: 9, owner_user_id: 42, status: 'in_progress' }),
            });
            const { result } = renderHook(() => useIssuesPageState('en'), {
                wrapper: ({ children }) => (
                    <MemoryRouter initialEntries={[`/issues?${query.toString()}`]}>
                        {children}
                    </MemoryRouter>
                ),
            });

            await waitFor(() => expect(listIssuesSpy).toHaveBeenCalled());
            await act(async () => {
                await result.current.exportIssueEvaluation({ format: 'csv', asOfDate: '2026-04-20' });
            });

            expect(exportSpy).toHaveBeenCalledWith({
                format: 'csv',
                asOfDate: '2026-04-20',
                filters: expect.objectContaining({
                    departmentId: 9,
                    ownerUserId: 42,
                    status: 'in_progress',
                }) as unknown,
            });
        });
    });

    describe('C-A6-08: hasPermission matches wildcard permissions (*:*)', () => {
        it('includes CRO (*:*) and resource/action wildcards in permission filters', () => {
            expect(hasPermission(['*:*'], 'risks', 'write')).toBe(true);
            expect(hasPermission(['*:*'], 'users', 'delete')).toBe(true);
            expect(hasPermission(['risks:*'], 'risks', 'delete')).toBe(true);
            expect(hasPermission(['*:read'], 'controls', 'read')).toBe(true);
            expect(hasPermission(['risks:read'], 'risks', 'write')).toBe(false);
            expect(hasPermission(['malformed'], 'risks', 'read')).toBe(false);
        });
    });

    describe('C-A6-09: Per-key concurrent toggle tracking and issue_* notification preferences', () => {
        it('defaults missing issue_* fields to true in notificationPreferencesSchema and preserves EN/CS locale parity', () => {
            const parsed = notificationPreferencesSchema.parse({
                approval_pending: true,
                approval_resolved: true,
                approval_cancelled: true,
                governed_approval_action_required: true,
                governed_approval_request_updates: true,
                kri_due_soon: true,
                kri_due_tomorrow: true,
                kri_overdue: true,
                kri_near_breach: true,
                kri_breach_detected: true,
                questionnaire_sent: true,
                questionnaire_due_soon: true,
                questionnaire_overdue: true,
                questionnaire_submitted: true,
                questionnaire_clarification_requested: true,
            });
            expect(parsed.issue_assigned).toBe(true);
            expect(parsed.issue_due_soon).toBe(true);
            expect(parsed.issue_overdue).toBe(true);
            expect(parsed.issue_exception_requested).toBe(true);
            expect(parsed.issue_exception_approved).toBe(true);

            const issueKeys = [
                'section_issues',
                'issue_assigned',
                'issue_assigned_desc',
                'issue_due_soon',
                'issue_due_soon_desc',
                'issue_overdue',
                'issue_overdue_desc',
                'issue_exception_requested',
                'issue_exception_requested_desc',
                'issue_exception_approved',
                'issue_exception_approved_desc',
            ] as const;
            for (const key of issueKeys) {
                expect(enSettings.notifications[key]).toBeTruthy();
                expect(csSettings.notifications[key]).toBeTruthy();
            }
        });

        it('renders all 5 issue_* switches and isolates concurrent toggles without clobbering state or premature unlock', async () => {
            const initial = makeNotificationPreferences();
            const firstUpdate = deferred<NotificationPreferences>();
            const secondUpdate = deferred<NotificationPreferences>();

            vi.spyOn(notificationsApi, 'getPreferences').mockResolvedValue(initial);
            vi.spyOn(notificationsApi, 'updatePreferences')
                .mockReturnValueOnce(firstUpdate.promise)
                .mockReturnValueOnce(secondUpdate.promise);

            render(
                <I18nextProvider i18n={i18n}>
                    <FeedbackProvider>
                        <NotificationSettings />
                    </FeedbackProvider>
                </I18nextProvider>,
            );

            const assignedSwitch = await screen.findByRole('switch', { name: /issue assigned/i });
            const overdueSwitch = screen.getByRole('switch', { name: /issue overdue/i });
            expect(screen.getByRole('switch', { name: /issue due soon/i })).toBeInTheDocument();
            expect(screen.getByRole('switch', { name: /issue exception requested/i })).toBeInTheDocument();
            expect(screen.getByRole('switch', { name: /issue exception approved/i })).toBeInTheDocument();

            fireEvent.click(assignedSwitch);
            fireEvent.click(overdueSwitch);

            expect(assignedSwitch).toBeDisabled();
            expect(overdueSwitch).toBeDisabled();
            expect(assignedSwitch).toHaveAttribute('aria-checked', 'false');
            expect(overdueSwitch).toHaveAttribute('aria-checked', 'false');

            // First server response arrives before second update committed on server.
            await act(async () => {
                firstUpdate.resolve({ ...initial, issue_assigned: false, issue_overdue: true });
                await Promise.resolve();
            });

            // Switch 1 unlocks, Switch 2 stays disabled AND preserves its optimistic false value.
            expect(assignedSwitch).not.toBeDisabled();
            expect(overdueSwitch).toBeDisabled();
            expect(assignedSwitch).toHaveAttribute('aria-checked', 'false');
            expect(overdueSwitch).toHaveAttribute('aria-checked', 'false');

            // Second update fails -> rolls back ONLY Switch 2, keeping Switch 1 false.
            await act(async () => {
                secondUpdate.reject(new Error('network fail'));
                await Promise.resolve();
            });

            await waitFor(() => expect(overdueSwitch).not.toBeDisabled());
            expect(assignedSwitch).toHaveAttribute('aria-checked', 'false');
            expect(overdueSwitch).toHaveAttribute('aria-checked', 'true');
        });

        it('preserves both toggled keys when the second concurrent PATCH resolves before the first PATCH', async () => {
            const initial = makeNotificationPreferences();
            const firstUpdate = deferred<NotificationPreferences>();
            const secondUpdate = deferred<NotificationPreferences>();

            vi.spyOn(notificationsApi, 'getPreferences').mockResolvedValue(initial);
            vi.spyOn(notificationsApi, 'updatePreferences')
                .mockReturnValueOnce(firstUpdate.promise)
                .mockReturnValueOnce(secondUpdate.promise);

            render(
                <I18nextProvider i18n={i18n}>
                    <FeedbackProvider>
                        <NotificationSettings />
                    </FeedbackProvider>
                </I18nextProvider>,
            );

            const assignedSwitch = await screen.findByRole('switch', { name: /issue assigned/i });
            const overdueSwitch = screen.getByRole('switch', { name: /issue overdue/i });

            fireEvent.click(assignedSwitch);
            fireEvent.click(overdueSwitch);

            // Second PATCH completes FIRST while first PATCH is still in flight.
            await act(async () => {
                secondUpdate.resolve({ ...initial, issue_assigned: true, issue_overdue: false });
                await Promise.resolve();
            });
            expect(overdueSwitch).not.toBeDisabled();
            expect(assignedSwitch).toBeDisabled();
            expect(overdueSwitch).toHaveAttribute('aria-checked', 'false');
            expect(assignedSwitch).toHaveAttribute('aria-checked', 'false');

            // First PATCH resolves SECOND with a stale snapshot where issue_overdue is still true.
            await act(async () => {
                firstUpdate.resolve({ ...initial, issue_assigned: false, issue_overdue: true });
                await Promise.resolve();
            });

            await waitFor(() => expect(assignedSwitch).not.toBeDisabled());
            expect(assignedSwitch).toHaveAttribute('aria-checked', 'false');
            expect(overdueSwitch).toHaveAttribute('aria-checked', 'false');
        });
    });

    describe('C-A6-10: Preference hydration skips redundant fetches on login and silent token rotation', () => {
        it('hydrates once on password login and does not reset or refetch on same-principal silent rotation', async () => {
            const userSession = makeTokenResponse(33, 'login-token-1');
            server.use(
                http.get('*/api/v1/auth/config', () => HttpResponse.json({
                    auth_mode: 'password',
                    demo_login_enabled: false,
                    password_login_enabled: true,
                    strict_capabilities: true,
                    sso: { enabled: false, provider: 'entra', scopes: [] },
                })),
            );
            vi.spyOn(authApi, 'login').mockResolvedValueOnce(userSession);
            const prefsGate = deferred<{ theme: 'dark'; language: 'en' }>();
            const prefGetSpy = vi.spyOn(preferencesApi, 'get').mockReturnValue(prefsGate.promise);

            const hydratedHistory: boolean[] = [];
            let loginFn!: (email: string, password: string) => Promise<AuthUser>;

            function Probe() {
                const { isPreferencesHydrated, login, user } = useAuth();
                loginFn = login;
                hydratedHistory.push(isPreferencesHydrated);
                return (
                    <div>
                        <output data-testid="user-id">{user?.id ?? 'anon'}</output>
                        <output data-testid="hydrated">{String(isPreferencesHydrated)}</output>
                    </div>
                );
            }

            render(
                <AuthProvider>
                    <Probe />
                </AuthProvider>,
            );

            await waitFor(() => expect(screen.getByTestId('hydrated')).toHaveTextContent('true'));
            expect(prefGetSpy).toHaveBeenCalledTimes(0);

            await act(async () => {
                await loginFn('user-33@example.test', 'correct-passphrase');
            });

            await waitFor(() => expect(screen.getByTestId('user-id')).toHaveTextContent('33'));
            expect(prefGetSpy).toHaveBeenCalledTimes(1);

            await act(async () => {
                prefsGate.resolve({ theme: 'dark', language: 'en' });
                await Promise.resolve();
            });
            await waitFor(() => expect(screen.getByTestId('hydrated')).toHaveTextContent('true'));

            hydratedHistory.length = 0;
            // Same-principal silent token rotation (same generation, new access token).
            act(() => {
                applyBootstrappedSession({ token: 'rotated-token-2', user: userSession.user });
            });

            await waitFor(() => expect(getSessionSnapshot().token).toBe('rotated-token-2'));
            await Promise.resolve();
            expect(prefGetSpy).toHaveBeenCalledTimes(1);
            expect(hydratedHistory.every(Boolean)).toBe(true);
        });

        it('resets isPreferencesHydrated and refetches preferences after logout and principal change', async () => {
            const firstUser = makeTokenResponse(33, 'principal-a-token');
            const secondUser = makeTokenResponse(44, 'principal-b-token');
            server.use(
                http.get('*/api/v1/auth/config', () => HttpResponse.json({
                    auth_mode: 'password',
                    demo_login_enabled: false,
                    password_login_enabled: true,
                    strict_capabilities: true,
                    sso: { enabled: false, provider: 'entra', scopes: [] },
                })),
            );
            vi.spyOn(authApi, 'login')
                .mockResolvedValueOnce(firstUser)
                .mockResolvedValueOnce(secondUser);
            vi.spyOn(authApi, 'logout').mockResolvedValueOnce(undefined);
            const firstPrefs = deferred<{ theme: 'dark'; language: 'en' }>();
            const secondPrefs = deferred<{ theme: 'light'; language: 'en' }>();
            const prefGetSpy = vi.spyOn(preferencesApi, 'get')
                .mockReturnValueOnce(firstPrefs.promise)
                .mockReturnValueOnce(secondPrefs.promise);

            let loginFn!: (email: string, password: string) => Promise<AuthUser>;
            let logoutFn!: () => Promise<void>;

            function Probe() {
                const { isPreferencesHydrated, login, logout, user } = useAuth();
                loginFn = login;
                logoutFn = logout;
                return (
                    <div>
                        <output data-testid="user-id">{user?.id ?? 'anon'}</output>
                        <output data-testid="hydrated">{String(isPreferencesHydrated)}</output>
                    </div>
                );
            }

            render(
                <AuthProvider>
                    <Probe />
                </AuthProvider>,
            );

            await waitFor(() => expect(screen.getByTestId('hydrated')).toHaveTextContent('true'));

            await act(async () => {
                await loginFn('user-33@example.test', 'pass-1');
            });
            await waitFor(() => expect(screen.getByTestId('user-id')).toHaveTextContent('33'));
            expect(prefGetSpy).toHaveBeenCalledTimes(1);

            await act(async () => {
                firstPrefs.resolve({ theme: 'dark', language: 'en' });
                await Promise.resolve();
            });
            await waitFor(() => expect(screen.getByTestId('hydrated')).toHaveTextContent('true'));

            await act(async () => {
                await logoutFn();
            });
            await waitFor(() => expect(screen.getByTestId('user-id')).toHaveTextContent('anon'));
            expect(screen.getByTestId('hydrated')).toHaveTextContent('true');

            await act(async () => {
                await loginFn('user-44@example.test', 'pass-2');
            });
            await waitFor(() => expect(screen.getByTestId('user-id')).toHaveTextContent('44'));
            expect(prefGetSpy).toHaveBeenCalledTimes(2);
            expect(screen.getByTestId('hydrated')).toHaveTextContent('false');

            await act(async () => {
                secondPrefs.resolve({ theme: 'light', language: 'en' });
                await Promise.resolve();
            });
            await waitFor(() => expect(screen.getByTestId('hydrated')).toHaveTextContent('true'));
        });
    });

    describe('C-A6-11: KRIHistoryEditModal & KRIValueModal timers, submit disable, and numeric input', () => {
        it('disables Submit after success and clears auto-close timer on unmount in KRIHistoryEditModal', async () => {
            vi.useFakeTimers();
            const onSuccess = vi.fn();
            const onClose = vi.fn();
            vi.spyOn(kriApi, 'requestHistoryEdit').mockResolvedValueOnce({
                id: 3,
                kri_id: 7,
                period_start: '2026-01-01',
                period_end: '2026-01-31',
                recorded_at: '2026-02-01T00:00:00Z',
                value: 80,
                lower_limit: 50,
                upper_limit: 100,
                unit: '%',
                breach_status: 'within',
            });

            const entry: KRIHistoryEntry = {
                id: 3,
                kri_id: 7,
                period_start: '2026-01-01',
                period_end: '2026-01-31',
                recorded_at: '2026-02-01T00:00:00Z',
                value: 95,
                lower_limit: 50,
                upper_limit: 100,
                unit: '%',
                breach_status: 'within',
            };

            const { unmount } = renderWithRouter(
                <KRIHistoryEditModal
                    isOpen
                    onClose={onClose}
                    kriId={7}
                    entry={entry}
                    onSuccess={onSuccess}
                />,
            );

            fireEvent.change(screen.getByRole('textbox', { name: /reason/i }), {
                target: { value: 'Corrected feed' },
            });
            const submitButton = screen.getByRole('button', { name: /submit/i });
            fireEvent.click(submitButton);

            await act(async () => {
                await Promise.resolve();
            });
            expect(submitButton).toBeDisabled();

            unmount();
            await act(async () => {
                await vi.advanceTimersByTimeAsync(2000);
            });
            expect(onSuccess).not.toHaveBeenCalled();
            expect(onClose).not.toHaveBeenCalled();
        });

        it('invokes onSuccess when manually closing KRIHistoryEditModal during pending auto-close and clears errorKey on value change', async () => {
            vi.useFakeTimers();
            const onSuccess = vi.fn();
            const onClose = vi.fn();
            vi.spyOn(kriApi, 'requestHistoryEdit').mockResolvedValueOnce({
                id: 3,
                kri_id: 7,
                period_start: '2026-01-01',
                period_end: '2026-01-31',
                recorded_at: '2026-02-01T00:00:00Z',
                value: 80,
                lower_limit: 50,
                upper_limit: 100,
                unit: '%',
                breach_status: 'within',
            });

            const entry: KRIHistoryEntry = {
                id: 3,
                kri_id: 7,
                period_start: '2026-01-01',
                period_end: '2026-01-31',
                recorded_at: '2026-02-01T00:00:00Z',
                value: 95,
                lower_limit: 50,
                upper_limit: 100,
                unit: '%',
                breach_status: 'within',
            };

            renderWithRouter(
                <KRIHistoryEditModal
                    isOpen
                    onClose={onClose}
                    kriId={7}
                    entry={entry}
                    onSuccess={onSuccess}
                />,
            );

            const valueInput = screen.getByDisplayValue('95');
            fireEvent.change(valueInput, { target: { value: '' } });
            fireEvent.change(screen.getByRole('textbox', { name: /reason/i }), {
                target: { value: 'Corrected feed' },
            });
            const form = valueInput.closest('form') as HTMLFormElement;
            fireEvent.submit(form);
            expect(screen.getByRole('alert')).toBeInTheDocument();

            fireEvent.change(valueInput, { target: { value: '80' } });
            expect(screen.queryByRole('alert')).not.toBeInTheDocument();

            fireEvent.click(screen.getByRole('button', { name: /submit/i }));
            await act(async () => {
                await Promise.resolve();
            });

            // Manually closing before the 1500ms timer expires invokes onSuccess once.
            fireEvent.click(screen.getByRole('button', { name: /cancel/i }));
            expect(onSuccess).toHaveBeenCalledTimes(1);
            expect(onClose).toHaveBeenCalledTimes(1);

            await act(async () => {
                await vi.advanceTimersByTimeAsync(2000);
            });
            expect(onSuccess).toHaveBeenCalledTimes(1);
        });

        it('allows clearing and entering negative decimals with step="any" and cleans up timer in KRIValueModal', async () => {
            vi.useFakeTimers();
            const onSuccess = vi.fn();
            const onClose = vi.fn();
            const recordSpy = vi.spyOn(kriApi, 'recordValue').mockResolvedValueOnce(makeKri({ current_value: -0.25 }));

            const { unmount } = renderWithRouter(
                <KRIValueModal
                    kri={makeKri({ current_value: 12 })}
                    isOpen
                    onClose={onClose}
                    onSuccess={onSuccess}
                />,
            );

            const input = screen.getByDisplayValue('12');
            expect(input).toHaveAttribute('step', 'any');

            fireEvent.change(input, { target: { value: '' } });
            expect(input).toHaveValue(null);

            // Submitting empty string shows validation error without calling API.
            fireEvent.click(screen.getAllByRole('button', { name: /record/i })[0]);
            expect(recordSpy).not.toHaveBeenCalled();
            expect(screen.getByRole('alert')).toBeInTheDocument();

            fireEvent.change(input, { target: { value: '-0.25' } });
            expect(input).toHaveValue(-0.25);

            fireEvent.click(screen.getAllByRole('button', { name: /record/i })[0]);
            await act(async () => {
                await Promise.resolve();
            });
            expect(recordSpy).toHaveBeenCalledWith(17, { value: -0.25 });

            unmount();
            await act(async () => {
                await vi.advanceTimersByTimeAsync(2000);
            });
            expect(onSuccess).not.toHaveBeenCalled();
            expect(onClose).not.toHaveBeenCalled();
        });
    });

    describe('C-A6-12 / C-A6-13 / C-A6-19: Cancellation guards, translated KRI errors, gross score, debounce, and ResolveOrphan init recovery', () => {
        it('translates save errors in useKriModalState without leaking raw backend messages and drops stale vendor search responses', async () => {
            const firstVendors = deferred<{ items: Array<{ id: number; name: string; is_archived: boolean }>; total: number; offset: number; limit: number }>();
            const secondVendors = deferred<{ items: Array<{ id: number; name: string; is_archived: boolean }>; total: number; offset: number; limit: number }>();

            vi.spyOn(lookupApi, 'getRiskOwners').mockResolvedValue([]);
            const getVendorsSpy = vi.spyOn(vendorApi, 'getVendors')
                .mockReturnValueOnce(firstVendors.promise as never)
                .mockReturnValueOnce(secondVendors.promise as never);

            const initialKri = makeKri();
            const onClose = vi.fn();
            const onSave = vi.fn().mockRejectedValueOnce(new Error('SQL syntax error near table_x'));
            const { result } = renderHook(() => useKriModalState({
                isOpen: true,
                kri: initialKri,
                onClose,
                onSave,
            }));

            act(() => {
                result.current.setVendorSearch('beta');
            });
            await waitFor(() => expect(getVendorsSpy).toHaveBeenCalledTimes(2));

            await act(async () => {
                secondVendors.resolve({
                    items: [{ id: 2, name: 'Fresh Vendor', is_archived: false }],
                    total: 1,
                    offset: 0,
                    limit: 25,
                });
                await Promise.resolve();
            });
            expect(result.current.vendorOptions.map((v) => v.name)).toEqual(['Fresh Vendor']);

            await act(async () => {
                firstVendors.resolve({
                    items: [{ id: 1, name: 'Stale Vendor', is_archived: false }],
                    total: 1,
                    offset: 0,
                    limit: 25,
                });
                await Promise.resolve();
            });
            expect(result.current.vendorOptions.map((v) => v.name)).toEqual(['Fresh Vendor']);

            await act(async () => {
                await result.current.handleSave();
            });
            expect(result.current.error).toBe('Failed to save KRI.');
            expect(result.current.error).not.toContain('SQL syntax error');
        });

        it('ignores stale out-of-order generic risk responses in useKriLookups', async () => {
            const firstRisks = deferred<{ items: RiskSummary[]; total: number; offset: number; limit: number }>();
            const secondRisks = deferred<{ items: RiskSummary[]; total: number; offset: number; limit: number }>();

            vi.spyOn(lookupApi, 'getRiskOwners').mockResolvedValue([]);
            vi.spyOn(vendorApi, 'getVendors').mockResolvedValue({ items: [], total: 0, offset: 0, limit: 25 });
            const getRisksSpy = vi.spyOn(riskApi, 'getRisks')
                .mockReturnValueOnce(firstRisks.promise)
                .mockReturnValueOnce(secondRisks.promise);

            const { result, rerender } = renderHook(
                ({ search }) => useKriLookups({
                    debouncedRiskSearch: search,
                    debouncedVendorSearch: '',
                    isEdit: false,
                    riskId: undefined,
                    selectedCategory: '',
                    selectedDeptId: '',
                    selectedProcess: '',
                    showOnlyVendorLinkedRisks: false,
                    vendorContext: null,
                }),
                { initialProps: { search: 'first' } },
            );

            rerender({ search: 'second' });
            await waitFor(() => expect(getRisksSpy).toHaveBeenCalledTimes(2));

            await act(async () => {
                secondRisks.resolve({ items: [makeRiskSummary(2, 'Fresh Risk')], total: 1, offset: 0, limit: 50 });
                await Promise.resolve();
            });
            expect(result.current.genericRisks.map((r) => r.name)).toEqual(['Fresh Risk']);

            await act(async () => {
                firstRisks.resolve({ items: [makeRiskSummary(1, 'Stale Risk')], total: 1, offset: 0, limit: 50 });
                await Promise.resolve();
            });
            expect(result.current.genericRisks.map((r) => r.name)).toEqual(['Fresh Risk']);
        });

        it('translates KRIFormContainer submit errors via toUiMessageKey without leaking raw backend messages', async () => {
            vi.spyOn(riskApi, 'getRisks').mockResolvedValue({
                items: [makeRiskSummary(1, 'Operational Risk')],
                total: 1,
                offset: 0,
                limit: 50,
            });
            vi.spyOn(lookupApi, 'getRiskOwners').mockResolvedValue([]);
            vi.spyOn(vendorApi, 'getVendors').mockResolvedValue({
                items: [],
                total: 0,
                offset: 0,
                limit: 25,
            });
            vi.spyOn(kriApi, 'createKRI').mockRejectedValueOnce(new ApiClientError({
                status: 500,
                code: 'SERVER_ERROR',
                messageKey: 'errorKeys.server',
                rawMessage: 'Sensitive SQL stacktrace from createKRI',
            }));

            renderWithRouter(<KRIFormContainer />);
            await screen.findByText('Operational Risk');
            fireEvent.click(screen.getByRole('button', { name: /Operational Risk/i }));
            fireEvent.click(screen.getByRole('button', { name: /Next|Další/i }));

            fireEvent.change(screen.getByPlaceholderText(/Customer complaint rate|Míra stížností zákazníků/i), {
                target: { value: 'Leak Test KRI' },
            });
            fireEvent.change(screen.getByPlaceholderText(/Describe what this KRI measures|Popište, co tento KRI měří/i), {
                target: { value: 'Ensures backend errors stay localized.' },
            });
            fireEvent.click(screen.getByRole('button', { name: /Create KRI|Vytvořit KRI/i }));

            const alert = await screen.findByRole('alert');
            expect(alert).toHaveTextContent('Server error. Please try again later.');
            expect(alert).not.toHaveTextContent('Sensitive SQL stacktrace');
        });

        it('displays gross_score for gross drilldown and ignores stale cell responses in RiskDrilldownModal', async () => {
            const cellA = deferred<Awaited<ReturnType<typeof dashboardApi.fetchRisksByCell>>>();
            const cellB = deferred<Awaited<ReturnType<typeof dashboardApi.fetchRisksByCell>>>();
            vi.spyOn(riskHubApi, 'getConfigValue').mockImplementation((key: string) => {
                if (key.includes('critical')) return Promise.resolve({ key, value: 20, value_type: 'integer' });
                if (key.includes('high')) return Promise.resolve({ key, value: 12, value_type: 'integer' });
                return Promise.resolve({ key, value: 6, value_type: 'integer' });
            });
            vi.spyOn(dashboardApi, 'fetchRisksByCell')
                .mockReturnValueOnce(cellA.promise)
                .mockReturnValueOnce(cellB.promise);

            const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
            const { rerender } = render(
                <QueryClientProvider client={queryClient}>
                    <DashboardFilterProvider>
                        <MemoryRouter>
                            <RiskDrilldownModal isOpen onClose={vi.fn()} probability={4} impact={5} riskType="gross" />
                        </MemoryRouter>
                    </DashboardFilterProvider>
                </QueryClientProvider>,
            );

            rerender(
                <QueryClientProvider client={queryClient}>
                    <DashboardFilterProvider>
                        <MemoryRouter>
                            <RiskDrilldownModal isOpen onClose={vi.fn()} probability={5} impact={4} riskType="gross" />
                        </MemoryRouter>
                    </DashboardFilterProvider>
                </QueryClientProvider>,
            );

            await act(async () => {
                cellB.resolve([{
                    id: 2,
                    risk_id_code: 'R-2',
                    name: 'Gross Score Risk',
                    description: 'Gross test',
                    gross_score: 20,
                    net_score: 4,
                    department_name: 'Risk',
                }]);
                await Promise.resolve();
            });

            expect(await screen.findByText('Gross Score Risk')).toBeInTheDocument();
            expect(screen.getAllByText(/20/).length).toBeGreaterThanOrEqual(2);

            await act(async () => {
                cellA.resolve([{
                    id: 1,
                    risk_id_code: 'R-1',
                    name: 'Stale Cell Risk',
                    description: 'Should not appear',
                    gross_score: 16,
                    net_score: 4,
                    department_name: 'Ops',
                }]);
                await Promise.resolve();
            });

            expect(screen.getByText('Gross Score Risk')).toBeInTheDocument();
            expect(screen.queryByText('Stale Cell Risk')).not.toBeInTheDocument();
            queryClient.clear();
        });

        it('ignores stale out-of-order quarterly comparison responses in useQuarterlyComparisonData', async () => {
            const firstComparison = deferred<DashboardQuarterlyComparison>();
            const secondComparison = deferred<DashboardQuarterlyComparison>();

            vi.spyOn(dashboardApi, 'fetchAvailablePeriods').mockResolvedValue({
                years: [2025, 2026],
                current_quarter: '2026-Q2',
            });
            const fetchCompSpy = vi.spyOn(dashboardApi, 'fetchQuarterlyComparison')
                .mockReturnValueOnce(firstComparison.promise)
                .mockReturnValueOnce(secondComparison.promise);

            const { result } = renderHook(() => useQuarterlyComparisonData());
            await waitFor(() => expect(fetchCompSpy).toHaveBeenCalledTimes(1));

            act(() => {
                result.current.setCompareYear(2025);
                result.current.setCompareQuarter(4);
            });
            await waitFor(() => expect(fetchCompSpy).toHaveBeenCalledTimes(2));

            await act(async () => {
                secondComparison.resolve(makeQuarterlyData(99));
                await Promise.resolve();
            });
            expect(result.current.data?.this_quarter.new_risks).toBe(99);

            await act(async () => {
                firstComparison.resolve(makeQuarterlyData(11));
                await Promise.resolve();
            });
            expect(result.current.data?.this_quarter.new_risks).toBe(99);
        });

        it('debounces search filters by 250ms and drops stale responses in riskQuestionnairePanelState', async () => {
            vi.useFakeTimers();
            const { result: filterResult } = renderHook(() => useRiskQuestionnaireFilters());

            act(() => {
                filterResult.current.setProcess('Pay');
                filterResult.current.setProcess('Payments');
            });
            expect(filterResult.current.filters.process).toBeUndefined();

            act(() => {
                vi.advanceTimersByTime(249);
            });
            expect(filterResult.current.filters.process).toBeUndefined();

            act(() => {
                vi.advanceTimersByTime(1);
            });
            expect(filterResult.current.filters.process).toBe('Payments');
            vi.useRealTimers();

            const firstFetch = deferred<{ items: RiskSummary[]; total: number; offset: number; limit: number }>();
            const secondFetch = deferred<{ items: RiskSummary[]; total: number; offset: number; limit: number }>();
            vi.spyOn(riskApi, 'getRisks')
                .mockReturnValueOnce(firstFetch.promise)
                .mockReturnValueOnce(secondFetch.promise);

            const { result: risksResult } = renderHook(() => useRiskQuestionnaireRisks({ status: 'active' }));

            let p1!: Promise<void>;
            let p2!: Promise<void>;
            act(() => {
                p1 = risksResult.current.fetchRisks();
                p2 = risksResult.current.fetchRisks();
            });

            await act(async () => {
                secondFetch.resolve({ items: [makeRiskSummary(2, 'Latest Queue Risk')], total: 1, offset: 0, limit: 50 });
                await p2;
            });
            expect(risksResult.current.risks.map((r) => r.name)).toEqual(['Latest Queue Risk']);

            await act(async () => {
                firstFetch.resolve({ items: [makeRiskSummary(1, 'Stale Queue Risk')], total: 1, offset: 0, limit: 50 });
                await p1;
            });
            expect(risksResult.current.risks.map((r) => r.name)).toEqual(['Latest Queue Risk']);
        });

        it('renders ErrorState + Retry on init failure, eliminates post-init duplicate lookups, and guards control/risk fetches in ResolveOrphanModal', async () => {
            const ownersSpy = vi.spyOn(lookupApi, 'getProcessOwners')
                .mockRejectedValueOnce(new Error('Lookup service offline'))
                .mockResolvedValue([{
                    id: 5,
                    name: 'Recovered Owner',
                    email: 'owner@example.test',
                    department_id: 3,
                    department_name: 'Operations',
                    role_name: 'manager',
                }]);
            const deptsSpy = vi.spyOn(lookupApi, 'getProcessDepartments')
                .mockResolvedValue([{ id: 3, name: 'Operations', code: 'OPS' }]);

            const user = userEvent.setup();
            render(
                <ResolveOrphanModal
                    isOpen
                    onClose={vi.fn()}
                    onResolved={vi.fn()}
                    orphan={makeOrphan()}
                />,
            );

            // Init error renders ErrorState + Retry instead of stranding on LoadingState.
            const retryButton = await screen.findByRole('button', { name: /retry|zkusit znovu/i });
            expect(screen.queryByText(/initializing|inicializace/i)).not.toBeInTheDocument();

            await user.click(retryButton);
            expect(await screen.findByTestId('resolve-orphan-ready')).toBeInTheDocument();
            expect(screen.getByText('Recovered Owner')).toBeInTheDocument();

            // Wait past the 200ms debounce window: no duplicate post-init owner/dept lookup fires.
            await act(async () => {
                await new Promise((resolve) => setTimeout(resolve, 300));
            });
            expect(ownersSpy).toHaveBeenCalledTimes(2); // 1 failed init + 1 retry init
            expect(deptsSpy).toHaveBeenCalledTimes(2);
        });

        it('ignores late fetchControlStatus and loadRisks results after switching orphan in ResolveOrphanModal', async () => {
            const staleLinkedRisks = deferred<Array<{ id: number; name: string }>>();
            const staleRisks = deferred<{ items: RiskSummary[]; total: number; offset: number; limit: number }>();

            vi.spyOn(userApi, 'listUsers').mockResolvedValue([{
                id: 7,
                name: 'Ops Owner',
                email: 'ops@example.test',
                is_active: true,
                department_id: 3,
                department_name: 'Operations',
            } as never]);
            vi.spyOn(departmentApi, 'getDepartments').mockResolvedValue([{
                id: 3,
                name: 'Operations',
                code: 'OPS',
            } as never]);
            const getLinkedRisksSpy = vi.spyOn(controlApi, 'getLinkedRisks')
                .mockReturnValueOnce(staleLinkedRisks.promise as never)
                .mockResolvedValueOnce([{ id: 90, name: 'Current Control Risk' } as never]);
            vi.spyOn(riskApi, 'getRisks')
                .mockReturnValueOnce(staleRisks.promise)
                .mockResolvedValueOnce({
                    items: [makeRiskSummary(90, 'Current Control Risk')],
                    total: 1,
                    offset: 0,
                    limit: 100,
                });

            const controlA = makeOrphan({
                id: 601,
                item_type: 'control',
                item_id: 11,
                item_name: 'Control A',
                capabilities: {
                    can_resolve: true,
                    can_view_detail: true,
                    requires_department: false,
                    requires_owner: true,
                    requires_risk: true,
                },
            });
            const controlB = makeOrphan({
                id: 602,
                item_type: 'control',
                item_id: 12,
                item_name: 'Control B',
                capabilities: {
                    can_resolve: true,
                    can_view_detail: true,
                    requires_department: false,
                    requires_owner: true,
                    requires_risk: true,
                },
            });

            const { rerender } = render(
                <ResolveOrphanModal isOpen onClose={vi.fn()} onResolved={vi.fn()} orphan={controlA} />,
            );
            await waitFor(() => expect(getLinkedRisksSpy).toHaveBeenCalledTimes(1));

            rerender(
                <ResolveOrphanModal isOpen onClose={vi.fn()} onResolved={vi.fn()} orphan={controlB} />,
            );
            expect(await screen.findByText('Control B')).toBeInTheDocument();
            expect(await screen.findByText('Current Control Risk')).toBeInTheDocument();

            await act(async () => {
                staleLinkedRisks.resolve([{ id: 1, name: 'Stale Control Risk' }]);
                staleRisks.resolve({ items: [makeRiskSummary(1, 'Stale Control Risk')], total: 1, offset: 0, limit: 100 });
                await Promise.all([staleLinkedRisks.promise, staleRisks.promise]);
            });

            expect(screen.getByText('Current Control Risk')).toBeInTheDocument();
            expect(screen.queryByText('Stale Control Risk')).not.toBeInTheDocument();
        });
    });
});
