import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { setI18n } from 'react-i18next';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AuthProvider } from '@/contexts/AuthContext';
import { LanguageProvider, useLanguageContext } from '@/contexts/LanguageContext';
import i18n from '@/i18n';

function LanguageProbe() {
    const { language } = useLanguageContext();
    return <span data-testid="language">{language}</span>;
}

describe('LanguageProvider <html lang> contract (AX-09)', () => {
    beforeEach(async () => {
        localStorage.clear();
        document.documentElement.lang = 'en';
        await i18n.changeLanguage('en');
    });

    afterEach(async () => {
        await i18n.changeLanguage('en');
        document.documentElement.lang = 'en';
    });

    it('keeps the document language in sync with the in-app language on every change', async () => {
        render(
            <AuthProvider>
                <LanguageProvider>
                    <LanguageProbe />
                </LanguageProvider>
            </AuthProvider>,
        );

        await waitFor(() => expect(document.documentElement.lang).toBe('en'));

        await act(async () => {
            await i18n.changeLanguage('cs');
        });
        await waitFor(() => expect(screen.getByTestId('language')).toHaveTextContent('cs'));
        expect(document.documentElement.lang).toBe('cs');

        await act(async () => {
            await i18n.changeLanguage('en');
        });
        await waitFor(() => expect(document.documentElement.lang).toBe('en'));
    });

    it('normalizes a regional i18n language to the supported document language', async () => {
        document.documentElement.lang = '';
        render(
            <AuthProvider>
                <LanguageProvider>
                    <LanguageProbe />
                </LanguageProvider>
            </AuthProvider>,
        );

        await act(async () => {
            await i18n.changeLanguage('cs-CZ');
        });
        await waitFor(() => expect(document.documentElement.lang).toBe('cs'));
    });

    it('seeds LanguageProvider confirmed language as cs on Czech cold boot without loading en boot resources', async () => {
        const testGlobal = globalThis as typeof globalThis & { __RISKHUB_TEST_I18N_RESOURCES__?: unknown };
        const savedTestResources = testGlobal.__RISKHUB_TEST_I18N_RESOURCES__;
        delete testGlobal.__RISKHUB_TEST_I18N_RESOURCES__;
        localStorage.setItem('riskhub-language', 'cs');
        document.documentElement.lang = '';
        vi.resetModules();

        try {
            const [
                { default: coldI18n, i18nInitPromise },
                { AuthProvider: ColdAuthProvider },
                { LanguageProvider: ColdLanguageProvider, useLanguageContext: useColdLanguage },
                { preferencesApi },
                { applyBootstrappedSession, clearAuthenticatedSession },
            ] = await Promise.all([
                import('@/i18n'),
                import('@/contexts/AuthContext'),
                import('@/contexts/LanguageContext'),
                import('@/services/preferencesApi'),
                import('@/services/session'),
            ]);

            expect(coldI18n.language).toBe('cs');
            applyBootstrappedSession({
                token: 'cs-boot-token',
                user: {
                    id: 1,
                    email: 'cs@example.test',
                    name: 'Czech User',
                    role: 'employee',
                    role_display_name: 'Employee',
                    permissions: [],
                    effective_permissions: [],
                    access_scope: 'department',
                    scope_label: 'Department',
                },
            });
            vi.spyOn(preferencesApi, 'get').mockResolvedValue({ theme: 'riskhub', language: 'cs' });
            vi.spyOn(preferencesApi, 'update').mockRejectedValueOnce(new Error('save failed'));

            function ColdLanguageControls() {
                const { language, setLanguage, revertLanguage, syncStatus } = useColdLanguage();
                return (
                    <div>
                        <span data-testid="cold-language">{language}</span>
                        <span data-testid="cold-sync">{syncStatus}</span>
                        <button type="button" onClick={() => setLanguage('en')}>switch-en</button>
                        <button type="button" onClick={revertLanguage}>revert</button>
                    </div>
                );
            }

            render(
                <ColdAuthProvider>
                    <ColdLanguageProvider>
                        <ColdLanguageControls />
                    </ColdLanguageProvider>
                </ColdAuthProvider>,
            );

            expect(screen.getByTestId('cold-language')).toHaveTextContent('cs');
            await i18nInitPromise;
            expect(coldI18n.hasResourceBundle('en', 'common')).toBe(false);
            expect(document.documentElement.lang).toBe('cs');

            fireEvent.click(screen.getByRole('button', { name: 'switch-en' }));
            await waitFor(() => expect(screen.getByTestId('cold-sync')).toHaveTextContent('unsynced'));
            expect(screen.getByTestId('cold-language')).toHaveTextContent('en');

            fireEvent.click(screen.getByRole('button', { name: 'revert' }));
            await waitFor(() => expect(screen.getByTestId('cold-language')).toHaveTextContent('cs'));
            expect(document.documentElement.lang).toBe('cs');

            clearAuthenticatedSession({ clearBootstrap: true });
        } finally {
            testGlobal.__RISKHUB_TEST_I18N_RESOURCES__ = savedTestResources;
            setI18n(i18n);
            vi.restoreAllMocks();
            vi.resetModules();
        }
    });
});
