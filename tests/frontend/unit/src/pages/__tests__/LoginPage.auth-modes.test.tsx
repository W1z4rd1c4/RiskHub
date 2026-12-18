import type * as MockentraAuthModule from '@/services/entraAuth';
import { afterEach, describe, it, expect, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import userEvent from '@testing-library/user-event';
import { I18nextProvider } from 'react-i18next';

import { server } from '@test/mocks/server';
import { mockDemoPersonas } from '@test/mocks/handlers';
import { createTestQueryClient } from '@test/queryClient';
import i18n, {
    createDynamicLocaleBackend,
    createRetryableLocaleLoader,
    namespaces,
} from '@/i18n';
import { resources as czechResources } from '@/i18n/locales/cs';
import { resources as englishResources } from '@/i18n/locales/en';
import LoginPage from '@/pages/LoginPage';
import { clearAuthConfigCache } from '@/services/authConfig';
import { REQUEST_TIMEOUT_MS } from '@/services/api/requestRuntime';
import { __resetSessionStoreForTests, setSessionSnapshot } from '@/services/session/store';

const logoutRedirectMock = vi.fn<typeof MockentraAuthModule.entraAuth.logoutRedirect>();

vi.mock('@/services/entraAuth', () => ({
    entraAuth: {
        logoutRedirect: (...args: Parameters<typeof logoutRedirectMock>) => logoutRedirectMock(...args),
    },
}));

function renderWithQuery(
    ui: React.ReactElement,
    initialEntry = '/login',
    i18nInstance: typeof i18n = i18n,
) {
    const queryClient = createTestQueryClient();
    return render(
        <I18nextProvider i18n={i18nInstance}>
            <QueryClientProvider client={queryClient}>
                <MemoryRouter initialEntries={[initialEntry]}>
                    {ui}
                </MemoryRouter>
            </QueryClientProvider>
        </I18nextProvider>
    );
}

function createAbortablePendingResponse(signal?: AbortSignal): Promise<Response> {
    return new Promise<Response>((_resolve, reject) => {
        signal?.addEventListener('abort', () => {
            reject(new DOMException('The operation was aborted.', 'AbortError'));
        }, { once: true });
    });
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

describe('LoginPage auth modes', () => {
    afterEach(async () => {
        clearAuthConfigCache();
        __resetSessionStoreForTests();
        logoutRedirectMock.mockReset();
        vi.restoreAllMocks();
        vi.useRealTimers();
        await i18n.changeLanguage('en');
    });

    it('renders Microsoft login only in microsoft_sso mode', async () => {
        server.use(
            http.get('*/api/v1/auth/config', () => {
                return HttpResponse.json({
                    auth_mode: 'microsoft_sso',
                    demo_login_enabled: false,
                    password_login_enabled: false,
                    demo_personas: [],
                    sso: {
                        enabled: true,
                        provider: 'entra',
                        tenant_id: 'tenant',
                        client_id: 'client',
                        authority: 'https://login.microsoftonline.com/tenant',
                        scopes: ['openid', 'profile', 'email'],
                    },
                    sso_error: null,
                });
            }),
        );

        renderWithQuery(<LoginPage />);

        await screen.findByRole('button', { name: /microsoft/i });
        expect(screen.queryByRole('button', { name: /system admin/i })).not.toBeInTheDocument();
        // GAP-B-01: preview-only copy belongs to the preview route, never the live SSO login.
        const previewCopy = englishResources.auth.login_sso_prod;
        expect(screen.queryByText(previewCopy.button_hint)).not.toBeInTheDocument();
        expect(screen.queryByText(previewCopy.preview_note)).not.toBeInTheDocument();
    });

    it('keeps the confirmed production-login language after a chunk failure and lets the user retry', async () => {
        server.use(
            http.get('*/api/v1/auth/config', () => {
                return HttpResponse.json({
                    auth_mode: 'microsoft_sso',
                    demo_login_enabled: false,
                    password_login_enabled: false,
                    demo_personas: [],
                    sso: {
                        enabled: true,
                        provider: 'entra',
                        tenant_id: 'tenant',
                        client_id: 'client',
                        authority: 'https://login.microsoftonline.com/tenant',
                        scopes: ['openid', 'profile', 'email'],
                    },
                    sso_error: null,
                });
            }),
        );
        localStorage.setItem('riskhub-language', 'en');
        const importCzech = vi.fn()
            .mockRejectedValueOnce(new Error('locale chunk unavailable'))
            .mockImplementationOnce(() => import('@/i18n/locales/cs'));
        const instance = i18n.createInstance();
        await instance
            .use(createDynamicLocaleBackend(createRetryableLocaleLoader({
                en: () => import('@/i18n/locales/en'),
                cs: importCzech,
            })))
            .init({
                lng: 'en',
                fallbackLng: false,
                supportedLngs: ['en', 'cs'],
                nonExplicitSupportedLngs: true,
                defaultNS: 'common',
                ns: namespaces,
                partialBundledLanguages: true,
                resources: { en: englishResources },
                react: { useSuspense: false },
            });
        const user = userEvent.setup({ delay: null });

        renderWithQuery(<LoginPage />, '/login', instance);
        // The loading view sits on the same public frame; wait for the SSO view's own switch.
        await screen.findByRole('button', { name: /continue with microsoft/i });
        const english = screen.getByRole('button', { name: 'EN' });
        const czech = screen.getByRole('button', { name: 'CS' });

        await user.click(czech);
        expect(await screen.findByText(/unable to connect to server\. please try again/i)).toBeInTheDocument();
        expect(english).toHaveAttribute('aria-pressed', 'true');
        expect(czech).toHaveAttribute('aria-pressed', 'false');
        expect(instance.language).toBe('en');
        expect(localStorage.getItem('riskhub-language')).toBe('en');

        await user.click(czech);
        await waitFor(() => expect(czech).toHaveAttribute('aria-pressed', 'true'));
        expect(instance.language).toBe('cs');
        expect(localStorage.getItem('riskhub-language')).toBe('cs');
        expect(importCzech).toHaveBeenCalledTimes(2);
        expect(screen.queryByText(/unable to connect to server\. please try again/i)).not.toBeInTheDocument();
    });

    it.each([
        ['success', false],
        ['failure', true],
    ] as const)(
        'ignores stale Czech locale %s after a newer English production-login intent',
        async (_outcome, rejectCzech) => {
            server.use(
                http.get('*/api/v1/auth/config', () => {
                    return HttpResponse.json({
                        auth_mode: 'microsoft_sso',
                        demo_login_enabled: false,
                        password_login_enabled: false,
                        demo_personas: [],
                        sso: {
                            enabled: true,
                            provider: 'entra',
                            tenant_id: 'tenant',
                            client_id: 'client',
                            authority: 'https://login.microsoftonline.com/tenant',
                            scopes: ['openid', 'profile', 'email'],
                        },
                        sso_error: null,
                    });
                }),
            );
            localStorage.setItem('riskhub-language', 'en');
            const czechActivation = deferred<void>();
            const englishActivation = deferred<void>();
            const instance = i18n.createInstance();
            await instance.init({
                lng: 'en',
                fallbackLng: false,
                supportedLngs: ['en', 'cs'],
                nonExplicitSupportedLngs: true,
                defaultNS: 'common',
                ns: namespaces,
                resources: {
                    en: englishResources,
                    cs: czechResources,
                },
                react: { useSuspense: false },
            });
            const loadLanguages = vi.spyOn(instance, 'loadLanguages');
            loadLanguages.mockImplementation((language, callback) => {
                const activation = language === 'cs' ? czechActivation : englishActivation;
                return activation.promise.then(
                    () => {
                        callback?.(undefined, instance.t);
                        return;
                    },
                    (error: unknown) => {
                        callback?.(error, instance.t);
                        return;
                    },
                );
            });
            renderWithQuery(<LoginPage />, '/login', instance);
            // The loading view sits on the same public frame; wait for the SSO view's own switch.
            await screen.findByRole('button', { name: /continue with microsoft/i });
            const english = screen.getByRole('button', { name: 'EN' });
            const czech = screen.getByRole('button', { name: 'CS' });

            fireEvent.click(czech);
            await waitFor(() => expect(loadLanguages).toHaveBeenCalledWith('cs', expect.any(Function)));
            localStorage.setItem('riskhub-language', 'pending-current-intent');
            fireEvent.click(english);
            await waitFor(() => expect(loadLanguages).toHaveBeenCalledWith('en', expect.any(Function)));
            await act(async () => {
                englishActivation.resolve();
                await englishActivation.promise;
            });
            await waitFor(() => expect(localStorage.getItem('riskhub-language')).toBe('en'));

            await act(async () => {
                if (rejectCzech) {
                    czechActivation.reject(new Error('stale Czech load failed'));
                    await czechActivation.promise.catch(() => undefined);
                } else {
                    czechActivation.resolve();
                    await czechActivation.promise;
                }
                await new Promise((resolve) => setTimeout(resolve, 25));
            });
            expect(english).toHaveAttribute('aria-pressed', 'true');
            expect(czech).toHaveAttribute('aria-pressed', 'false');
            expect(instance.language).toBe('en');
            expect(localStorage.getItem('riskhub-language')).toBe('en');
            expect(screen.queryByText(/unable to connect to server\. please try again/i)).not.toBeInTheDocument();
        },
    );

    it('keeps the production copy in the language chosen on the loading view (one public-frame switch)', async () => {
        const config = deferred<void>();
        server.use(
            http.get('*/api/v1/auth/config', async () => {
                await config.promise;
                return HttpResponse.json({
                    auth_mode: 'microsoft_sso',
                    demo_login_enabled: false,
                    password_login_enabled: false,
                    demo_personas: [],
                    sso: {
                        enabled: true,
                        provider: 'entra',
                        tenant_id: 'tenant',
                        client_id: 'client',
                        authority: 'https://login.microsoftonline.com/tenant',
                        scopes: ['openid', 'profile', 'email'],
                    },
                    sso_error: null,
                });
            }),
        );
        localStorage.setItem('riskhub-language', 'en');
        const instance = i18n.createInstance();
        await instance.init({
            lng: 'en',
            fallbackLng: false,
            supportedLngs: ['en', 'cs'],
            nonExplicitSupportedLngs: true,
            defaultNS: 'common',
            ns: namespaces,
            resources: { en: englishResources, cs: czechResources },
            react: { useSuspense: false },
        });
        const changeLanguage = vi.spyOn(instance, 'changeLanguage');
        const user = userEvent.setup({ delay: null });
        renderWithQuery(<LoginPage />, '/login', instance);

        // The loading state is already the public frame, with its language switch.
        expect(await screen.findByRole('heading', { level: 1, name: 'Sign In' })).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'CS' }));
        await waitFor(() => expect(instance.language).toBe('cs'));

        await act(async () => {
            config.resolve();
            await config.promise;
        });
        const czechCopy = czechResources.auth.login_sso_prod;
        expect(await screen.findByRole('heading', { level: 1, name: czechCopy.title })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: czechCopy.button_label })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'CS' })).toHaveAttribute('aria-pressed', 'true');
        // Following `languageChanged` only mirrors the active language into the production copy;
        // it never switches the language again (no event loop).
        expect(changeLanguage).toHaveBeenCalledTimes(1);
        expect(changeLanguage).toHaveBeenCalledWith('cs', expect.any(Function));
    });

    it('keeps demo account picker in hybrid_dev mode', async () => {
        server.use(
            http.get('*/api/v1/auth/config', () => {
                return HttpResponse.json({
                    auth_mode: 'hybrid_dev',
                    demo_login_enabled: true,
                    password_login_enabled: true,
                    demo_personas: mockDemoPersonas,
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
            }),
        );

        renderWithQuery(<LoginPage />);

        await screen.findByRole('button', { name: /system admin/i });
        expect(screen.getByRole('button', { name: /klára černá/i })).toBeInTheDocument();
        const grid = screen.getByTestId('demo-persona-grid');
        expect(grid).toHaveClass('lg:grid-cols-5');
        expect(grid.children).toHaveLength(10);
    });

    it('submits demo login using email payload and keeps 4xx failures on the normal error path', async () => {
        let capturedBody: unknown = null;
        server.use(
            http.get('*/api/v1/auth/config', () => {
                return HttpResponse.json({
                    auth_mode: 'hybrid_dev',
                    demo_login_enabled: true,
                    password_login_enabled: true,
                    demo_personas: mockDemoPersonas,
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
            }),
            http.post('*/api/v1/auth/demo-login', async ({ request }) => {
                capturedBody = await request.json();
                return HttpResponse.json({ detail: 'forced test failure' }, { status: 400 });
            }),
        );

        const user = userEvent.setup({ delay: null });
        renderWithQuery(<LoginPage />);
        const button = await screen.findByRole('button', { name: /system admin/i });

        await user.click(button);

        await waitFor(() => {
            expect(capturedBody).toEqual({ email: 'admin@riskhub.local' });
        });
        expect(await screen.findByText(/demo login failed/i)).toBeInTheDocument();
        expect(screen.queryByText(/login unavailable/i)).not.toBeInTheDocument();
    });

    it('replaces hanging auth-config loading with an unavailable state', async () => {
        vi.useFakeTimers();
        const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
            const url = input instanceof Request ? input.url : input.toString();
            if (!url.endsWith('/api/v1/auth/config')) {
                throw new Error(`Unexpected fetch call: ${url}`);
            }
            return createAbortablePendingResponse(init?.signal ?? undefined);
        });

        renderWithQuery(<LoginPage />);

        await act(async () => {
            await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS + 1);
            await Promise.resolve();
        });

        expect(screen.getByText(/login unavailable/i)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /retry/i })).toBeInTheDocument();
        fetchSpy.mockRestore();
    });

    it('replaces hanging demo login requests with an unavailable banner and clears the button spinner', async () => {
        server.use(
            http.get('*/api/v1/auth/config', () => {
                return HttpResponse.json({
                    auth_mode: 'hybrid_dev',
                    demo_login_enabled: true,
                    password_login_enabled: true,
                    demo_personas: mockDemoPersonas,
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
            }),
        );

        renderWithQuery(<LoginPage />);
        const button = await screen.findByRole('button', { name: /system admin/i });

        vi.useFakeTimers();
        const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
            const url = input instanceof Request ? input.url : input.toString();
            if (!url.endsWith('/api/v1/auth/demo-login')) {
                throw new Error(`Unexpected fetch call: ${url}`);
            }
            return createAbortablePendingResponse(init?.signal ?? undefined);
        });

        fireEvent.click(button);

        await act(async () => {
            await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS + 1);
            await Promise.resolve();
        });

        expect(screen.getByText(/authentication service/i)).toBeInTheDocument();
        expect(screen.queryByText(/demo login failed/i)).not.toBeInTheDocument();
        expect(button.querySelector('.animate-spin')).toBeNull();
        fetchSpy.mockRestore();
    });

    it('shows a session-recovery failure banner after protected-route redirect', async () => {
        server.use(
            http.get('*/api/v1/auth/config', () => {
                return HttpResponse.json({
                    auth_mode: 'hybrid_dev',
                    demo_login_enabled: true,
                    password_login_enabled: true,
                    demo_personas: mockDemoPersonas,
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
            }),
        );

        renderWithQuery(<LoginPage />, '/login?authError=service_unavailable&returnTo=%2F');

        expect(await screen.findByText(/authentication service is unavailable/i)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /system admin/i })).toBeInTheDocument();
    });

    it('shows a Microsoft sign-out recovery banner and retry action after incomplete SSO logout', async () => {
        server.use(
            http.get('*/api/v1/auth/config', () => {
                return HttpResponse.json({
                    auth_mode: 'microsoft_sso',
                    demo_login_enabled: false,
                    password_login_enabled: false,
                    demo_personas: [],
                    sso: {
                        enabled: true,
                        provider: 'entra',
                        tenant_id: 'tenant',
                        client_id: 'client',
                        authority: 'https://login.microsoftonline.com/tenant',
                        scopes: ['openid', 'profile', 'email'],
                    },
                    sso_error: null,
                });
            }),
        );
        await act(() => {
            setSessionSnapshot((previous) => ({
                ...previous,
                token: null,
                user: null,
                bootstrapStatus: 'anonymous',
                bootstrapError: null,
                logoutPending: false,
                logoutErrorKey: 'errorKeys.sso_logout_incomplete',
            }));
            return Promise.resolve();
        });

        const user = userEvent.setup({ delay: null });
        renderWithQuery(<LoginPage />);

        expect(await screen.findByText(/microsoft sign-out did not complete/i)).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: /complete microsoft sign-out/i }));
        expect(logoutRedirectMock).toHaveBeenCalledTimes(1);
    });

    it('keeps Microsoft sign-out recovery visible when auth config fails', async () => {
        logoutRedirectMock.mockRejectedValueOnce(new Error('redirect failed'));
        server.use(
            http.get('*/api/v1/auth/config', () => {
                return HttpResponse.json({ detail: 'unavailable' }, { status: 503 });
            }),
        );
        await act(() => {
            setSessionSnapshot((previous) => ({
                ...previous,
                token: null,
                user: null,
                bootstrapStatus: 'anonymous',
                bootstrapError: null,
                logoutPending: false,
                logoutErrorKey: 'errorKeys.sso_logout_incomplete',
            }));
            return Promise.resolve();
        });

        const user = userEvent.setup({ delay: null });
        renderWithQuery(<LoginPage />);

        expect(await screen.findByText(/login unavailable/i)).toBeInTheDocument();
        expect(screen.getByText(/microsoft sign-out did not complete/i)).toBeInTheDocument();

        const recoveryButton = screen.getByRole('button', { name: /complete microsoft sign-out/i });
        await user.click(recoveryButton);

        await waitFor(() => {
            expect(logoutRedirectMock).toHaveBeenCalledTimes(1);
            expect(recoveryButton).toBeEnabled();
        });
        expect(screen.getByText(/microsoft sign-out did not complete/i)).toBeInTheDocument();
    });
});
