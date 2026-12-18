import { StrictMode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { I18nextProvider } from 'react-i18next';

import { RouteScope } from '@/App';
import { AuthProvider } from '@/contexts/AuthContext';
import i18n from '@/i18n';
import NativePublicPage from '@/pages/native/NativePublicPage';
import NativeSecurityPage from '@/pages/native/NativeSecurityPage';
import { clearAuthConfigCache } from '@/services/authConfig';
import type { AuthUser, TokenResponse } from '@/services/authApi';
import {
    __resetAuthSessionCoordinatorForTests,
    __resetExplicitLogoutSuppressionForTests,
    __resetSessionStoreForTests,
    __resetSilentSessionRefreshForTests,
    __setRefreshSessionHintForTests,
    applyAuthenticatedSession,
    clearAuthenticatedSession,
    clearRefreshSessionHint,
    getSessionSnapshot,
} from '@/services/session';
import { mockAuthUser } from '@test/mocks/handlers';
import { server } from '@test/mocks/server';

const VALID_GRANT = 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb';
const SECOND_GRANT = 'cccccccccccccccccccccccccccccccc.ddddddddddddddddddddddddddddddddddddddddddd';

const nativeConfig = {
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
};

function makeSession(id: number, token: string): TokenResponse {
    const meCapabilities: NonNullable<AuthUser['me_capabilities']> = {
        identity: {
            can_manage_own_credentials: true,
            can_invite_users: false,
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
        can_read_risks: false,
        can_read_controls: false,
        can_read_vendors: false,
        can_read_departments: false,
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

function deferred<T>() {
    let resolve!: (value: T) => void;
    let reject!: (reason?: unknown) => void;
    const promise = new Promise<T>((settle, fail) => {
        resolve = settle;
        reject = fail;
    });
    return { promise, resolve, reject };
}

function renderNativeRoute(path: string, security = false) {
    return render(
        <StrictMode>
            <I18nextProvider i18n={i18n}>
                <AuthProvider>
                    <MemoryRouter initialEntries={[path]}>
                        <RouteScope>
                            <Routes>
                                <Route
                                    path={path}
                                    element={security ? <NativeSecurityPage /> : <NativePublicPage />}
                                />
                                <Route path="/login" element={<div>Normal login</div>} />
                            </Routes>
                        </RouteScope>
                    </MemoryRouter>
                </AuthProvider>
            </I18nextProvider>
        </StrictMode>,
    );
}

describe('C-A1-01: Native fragment grant preservation and principal isolation', () => {
    afterEach(async () => {
        cleanup();
        vi.restoreAllMocks();
        window.history.replaceState(null, '', '/');
        clearAuthConfigCache();
        clearRefreshSessionHint();
        __resetExplicitLogoutSuppressionForTests();
        __resetSilentSessionRefreshForTests();
        __resetAuthSessionCoordinatorForTests();
        __resetSessionStoreForTests();
        await i18n.changeLanguage('en');
    });

    it('preserves the verify-email fragment grant across cold-boot silent refresh', async () => {
        const refreshGate = deferred<void>();
        const confirmBodies: Record<string, unknown>[] = [];
        const userSession = makeSession(11, 'refreshed-session-token');

        __setRefreshSessionHintForTests();
        window.history.replaceState(null, '', `/auth/local/verify-email#${VALID_GRANT}`);

        server.use(
            http.get('*/api/v1/auth/config', () => HttpResponse.json(nativeConfig)),
            http.post('*/api/v1/auth/refresh', async () => {
                await refreshGate.promise;
                return HttpResponse.json(userSession);
            }),
            http.get('*/api/v1/auth/local/account', () => HttpResponse.json({
                mfa_enabled: false,
                factor_required: false,
                mfa_policy: 'optional',
            })),
            http.post('*/api/v1/auth/local/recent-auth', () => HttpResponse.json({
                proof: 'verify-email-proof',
                expires_in: 300,
            })),
            http.post('*/api/v1/auth/local/email/confirm', async ({ request }) => {
                confirmBodies.push(await request.json() as Record<string, unknown>);
                return HttpResponse.json({ status: 'completed' });
            }),
        );

        renderNativeRoute('/auth/local/verify-email', true);
        expect(window.location.hash).toBe('');

        refreshGate.resolve();

        const user = userEvent.setup();
        const emailField = await screen.findByLabelText(/new email/i);
        expect(screen.queryByText(/open a current invitation or recovery link/i)).not.toBeInTheDocument();

        await user.type(emailField, 'updated@example.test');
        await user.type(screen.getByLabelText(/^password/i), 'current passphrase 123');
        await user.click(screen.getByRole('button', { name: /confirm change/i }));

        await screen.findByText(/Your security change is complete/);
        expect(confirmBodies).toEqual([{
            recent_auth_proof: 'verify-email-proof',
            grant: VALID_GRANT,
        }]);
    });

    it('preserves the verify-email fragment grant across inline NativeLoginView sign-in', async () => {
        const confirmBodies: Record<string, unknown>[] = [];
        const userSession = makeSession(12, 'inline-login-token');

        window.history.replaceState(null, '', `/auth/local/verify-email#${VALID_GRANT}`);

        server.use(
            http.get('*/api/v1/auth/config', () => HttpResponse.json(nativeConfig)),
            http.post('*/api/v1/auth/login', () => HttpResponse.json(userSession)),
            http.get('*/api/v1/auth/local/account', () => HttpResponse.json({
                mfa_enabled: false,
                factor_required: false,
                mfa_policy: 'optional',
            })),
            http.post('*/api/v1/auth/local/recent-auth', () => HttpResponse.json({
                proof: 'inline-email-proof',
                expires_in: 300,
            })),
            http.post('*/api/v1/auth/local/email/confirm', async ({ request }) => {
                confirmBodies.push(await request.json() as Record<string, unknown>);
                return HttpResponse.json({ status: 'completed' });
            }),
        );

        renderNativeRoute('/auth/local/verify-email', true);
        expect(window.location.hash).toBe('');

        const user = userEvent.setup();
        await user.type(await screen.findByLabelText(/^email/i), 'user-12@example.test');
        await user.type(screen.getByLabelText(/^password/i), 'current passphrase 123');
        await user.click(screen.getByRole('button', { name: /^sign in$/i }));

        const newEmailInput = await screen.findByLabelText(/new email/i);
        expect(screen.queryByText(/open a current invitation or recovery link/i)).not.toBeInTheDocument();

        await user.type(newEmailInput, 'new-address@example.test');
        await user.type(screen.getByLabelText(/^password/i), 'current passphrase 123');
        await user.click(screen.getByRole('button', { name: /confirm change/i }));

        await screen.findByText(/Your security change is complete/);
        expect(confirmBodies).toEqual([{
            recent_auth_proof: 'inline-email-proof',
            grant: VALID_GRANT,
        }]);
    });

    it.each([
        {
            path: '/auth/local/enroll',
            endpoint: '*/api/v1/auth/local/enrollment/start',
            field: /new password/i,
            value: 'Enrollment passphrase 123',
            reply: () => HttpResponse.json({ status: 'completed' }, { status: 202 }),
            expectedBody: { grant: VALID_GRANT, password: 'Enrollment passphrase 123' },
            doneText: /Your password is set/,
        },
        {
            path: '/auth/local/reset-password',
            endpoint: '*/api/v1/auth/local/password/reset/complete',
            field: /new password/i,
            value: 'Reset passphrase 456',
            reply: () => HttpResponse.json({ status: 'completed' }),
            expectedBody: { grant: VALID_GRANT, password: 'Reset passphrase 456' },
            doneText: /Your password is set/,
        },
        {
            path: '/auth/local/recover',
            endpoint: '*/api/v1/auth/local/recovery/start',
            field: /^password/i,
            value: 'Current passphrase 789',
            reply: () => HttpResponse.json({
                challenge: 'recovery-challenge',
                provisioning_uri: 'otpauth://totp/RiskHub?secret=JBSWY3DPEHPK3PXP',
                expires_in: 300,
            }),
            expectedBody: {
                grant: VALID_GRANT,
                current_password: 'Current passphrase 789',
            },
            doneText: /authenticator setup key/i,
        },
        {
            path: '/auth/local/recover-email',
            endpoint: '*/api/v1/auth/local/recovery/start',
            field: /^password/i,
            value: 'Current passphrase 789',
            extraPrimaryGrant: SECOND_GRANT,
            reply: () => HttpResponse.json({
                challenge: 'recovery-email-challenge',
                provisioning_uri: 'otpauth://totp/RiskHub?secret=JBSWY3DPEHPK3PXP',
                expires_in: 300,
            }),
            expectedBody: {
                grant: SECOND_GRANT,
                verified_email_grant: VALID_GRANT,
                current_password: 'Current passphrase 789',
            },
            doneText: /authenticator setup key/i,
        },
    ])('preserves the fragment grant on $path when background silent refresh authenticates', async ({
        path,
        endpoint,
        field,
        value,
        extraPrimaryGrant,
        reply,
        expectedBody,
        doneText,
    }) => {
        const refreshGate = deferred<void>();
        let refreshCompleted = false;
        const bodies: Record<string, unknown>[] = [];
        const userSession = makeSession(21, 'background-refresh-token');

        __setRefreshSessionHintForTests();
        window.history.replaceState(null, '', `${path}#${VALID_GRANT}`);

        server.use(
            http.get('*/api/v1/auth/config', () => HttpResponse.json(nativeConfig)),
            http.post('*/api/v1/auth/refresh', async () => {
                await refreshGate.promise;
                refreshCompleted = true;
                return HttpResponse.json(userSession);
            }),
            http.post(endpoint, async ({ request }) => {
                bodies.push(await request.json() as Record<string, unknown>);
                return reply();
            }),
        );

        renderNativeRoute(path, false);
        expect(window.location.hash).toBe('');
        await screen.findByLabelText(field);

        refreshGate.resolve();
        await waitFor(() => expect(refreshCompleted).toBe(true));

        const user = userEvent.setup();
        if (extraPrimaryGrant) {
            await user.type(screen.getByLabelText(/primary recovery/i), extraPrimaryGrant);
        }
        await user.type(screen.getByLabelText(field), value);
        await user.click(screen.getByRole('button', { name: /^continue$/i }));

        if (doneText.source.includes('authenticator')) {
            await screen.findByLabelText(doneText);
        } else {
            await screen.findByText(doneText);
        }
        expect(bodies).toEqual([expectedBody]);
    });

    it('still wipes the verify-email grant and form inputs on principal switch', async () => {
        const userA = makeSession(31, 'token-user-a');
        const userB = makeSession(32, 'token-user-b');
        window.history.replaceState(null, '', `/auth/local/verify-email#${VALID_GRANT}`);
        applyAuthenticatedSession(userA);

        server.use(
            http.get('*/api/v1/auth/config', () => HttpResponse.json(nativeConfig)),
            http.get('*/api/v1/auth/local/account', () => HttpResponse.json({
                mfa_enabled: false,
                factor_required: false,
                mfa_policy: 'optional',
            })),
        );

        renderNativeRoute('/auth/local/verify-email', true);
        const user = userEvent.setup();
        await user.type(await screen.findByLabelText(/new email/i), 'a-pending@example.test');
        await user.type(screen.getByLabelText(/^password/i), 'user-a-secret');

        act(() => {
            applyAuthenticatedSession(userB);
        });

        await screen.findByText(/open a current invitation or recovery link/i);
        expect(screen.queryByDisplayValue('user-a-secret')).not.toBeInTheDocument();
        expect(screen.queryByDisplayValue('a-pending@example.test')).not.toBeInTheDocument();
    });

    it('does not leak a wiped grant to another user who signs in after logout', async () => {
        const userA = makeSession(41, 'token-user-a');
        const userB = makeSession(42, 'token-user-b');
        window.history.replaceState(null, '', `/auth/local/verify-email#${VALID_GRANT}`);
        applyAuthenticatedSession(userA);

        server.use(
            http.get('*/api/v1/auth/config', () => HttpResponse.json(nativeConfig)),
            http.post('*/api/v1/auth/login', () => HttpResponse.json(userB)),
            http.get('*/api/v1/auth/local/account', () => HttpResponse.json({
                mfa_enabled: false,
                factor_required: false,
                mfa_policy: 'optional',
            })),
        );

        renderNativeRoute('/auth/local/verify-email', true);
        await screen.findByLabelText(/new email/i);

        act(() => {
            clearAuthenticatedSession();
        });

        const user = userEvent.setup();
        await user.type(await screen.findByLabelText(/^email/i), 'user-42@example.test');
        await user.type(screen.getByLabelText(/^password/i), 'user-b-passphrase');
        await user.click(screen.getByRole('button', { name: /^sign in$/i }));

        await screen.findByText(/open a current invitation or recovery link/i);
    });

    it('still discards display-once recovery codes if another session signs in after completion clear', async () => {
        const userA = makeSession(51, 'token-user-a');
        const userB = makeSession(52, 'token-user-b');
        applyAuthenticatedSession(userA);

        server.use(
            http.get('*/api/v1/auth/config', () => HttpResponse.json(nativeConfig)),
            http.get('*/api/v1/auth/local/account', () => HttpResponse.json({
                mfa_enabled: true,
                factor_required: true,
                mfa_policy: 'optional',
            })),
            http.post('*/api/v1/auth/local/recent-auth', () => HttpResponse.json({
                proof: 'codes-proof',
                expires_in: 300,
            })),
            http.post('*/api/v1/auth/local/recovery-codes/regenerate', () => HttpResponse.json({
                status: 'enrolled',
                recovery_codes: ['secret-backup-code-1', 'secret-backup-code-2'],
            })),
        );

        renderNativeRoute('/auth/local/security', true);
        const user = userEvent.setup();
        await user.selectOptions(await screen.findByLabelText(/what would you like/i), 'recovery_codes');
        await user.type(screen.getByLabelText(/^password/i), 'current passphrase 123');
        await user.type(screen.getByLabelText(/authentication code/i), '123456');
        await user.click(screen.getByRole('button', { name: /confirm change/i }));

        await screen.findByText('secret-backup-code-1');

        act(() => {
            applyAuthenticatedSession(userB);
        });

        await waitFor(() => {
            expect(screen.queryByText('secret-backup-code-1')).not.toBeInTheDocument();
        });
    });

    it('never forwards a background-refreshed bearer token into NativeFactor for public recovery or enrollment', async () => {
        const refreshGate = deferred<void>();
        const observedAuthHeaders: Array<string | null> = [];
        const userSession = makeSession(61, 'unrelated-background-bearer-token');

        __setRefreshSessionHintForTests();
        window.history.replaceState(null, '', `/auth/local/recover#${VALID_GRANT}`);

        server.use(
            http.get('*/api/v1/auth/config', () => HttpResponse.json(nativeConfig)),
            http.post('*/api/v1/auth/refresh', async () => {
                await refreshGate.promise;
                return HttpResponse.json(userSession);
            }),
            http.post('*/api/v1/auth/local/recovery/start', ({ request }) => {
                observedAuthHeaders.push(request.headers.get('authorization'));
                return HttpResponse.json({
                    challenge: 'public-recovery-challenge',
                    provisioning_uri: 'otpauth://totp/RiskHub?secret=JBSWY3DPEHPK3PXP',
                    expires_in: 300,
                });
            }),
            http.post('*/api/v1/auth/local/recovery/confirm', ({ request }) => {
                observedAuthHeaders.push(request.headers.get('authorization'));
                return HttpResponse.json({
                    status: 'enrolled',
                    recovery_codes: ['recovery-code-1'],
                    notification_status: 'pending',
                });
            }),
        );

        renderNativeRoute('/auth/local/recover', false);
        const passwordField = await screen.findByLabelText(/^password/i);

        refreshGate.resolve();
        await waitFor(() => expect(getSessionSnapshot().token).toBe('unrelated-background-bearer-token'));

        const user = userEvent.setup();
        await user.type(passwordField, 'Current passphrase 789');
        await user.click(screen.getByRole('button', { name: /^continue$/i }));

        const codeField = await screen.findByLabelText(/authentication code/i);
        await user.type(codeField, '123456');
        await user.click(screen.getByRole('button', { name: /^verify$/i }));

        await screen.findByText('recovery-code-1');
        expect(observedAuthHeaders).toEqual([null, null]);
    });

    it('resets emailSent and unchanged banners on principal switch', async () => {
        const userA = makeSession(71, 'token-user-71');
        const userB = makeSession(72, 'token-user-72');
        const userC = makeSession(73, 'token-user-73');
        applyAuthenticatedSession(userA);

        server.use(
            http.get('*/api/v1/auth/config', () => HttpResponse.json(nativeConfig)),
            http.get('*/api/v1/auth/local/account', () => HttpResponse.json({
                mfa_enabled: false,
                factor_required: false,
                mfa_policy: 'optional',
            })),
            http.post('*/api/v1/auth/local/recent-auth', () => HttpResponse.json({
                proof: 'status-reset-proof',
                expires_in: 300,
            })),
            http.post('*/api/v1/auth/local/password/change', () => HttpResponse.json({
                status: 'completed',
                reauthentication_required: false,
            })),
            http.post('*/api/v1/auth/local/email/change', () => HttpResponse.json({
                status: 'accepted',
            }, { status: 202 })),
        );

        renderNativeRoute('/auth/local/security', true);
        const user = userEvent.setup();

        // 1. Trigger unchanged password banner for User A, then switch to User B -> banner must clear.
        await user.type(await screen.findByLabelText(/new password/i), 'same passphrase 123');
        await user.type(screen.getByLabelText(/^password/i), 'same passphrase 123');
        await user.click(screen.getByRole('button', { name: /confirm change/i }));
        await screen.findByText(/This is your current password/i);

        act(() => {
            applyAuthenticatedSession(userB);
        });

        await screen.findByLabelText(/what would you like/i);
        expect(screen.queryByText(/This is your current password/i)).not.toBeInTheDocument();

        // 2. Trigger emailSent banner for User B, then switch to User C -> banner must clear and form return.
        await user.selectOptions(screen.getByLabelText(/what would you like/i), 'email_change');
        await user.type(screen.getByLabelText(/new email/i), 'user-b-new@example.test');
        await user.type(screen.getByLabelText(/^password/i), 'same passphrase 123');
        await user.click(screen.getByRole('button', { name: /confirm change/i }));
        await screen.findByText(/Check your new address for a verification link/i);

        act(() => {
            applyAuthenticatedSession(userC);
        });

        await screen.findByLabelText(/what would you like/i);
        expect(screen.queryByText(/Check your new address for a verification link/i)).not.toBeInTheDocument();
    });
});
