import { beforeEach, describe, expect, it, vi } from 'vitest';

import i18n from '@/i18n';
import { preferencesApi } from '@/services/preferencesApi';
import {
    LANGUAGE_KEY,
    getLocalTheme,
    saveLanguageToServer,
    saveThemeToServer,
    syncPreferencesFromServer,
} from '@/utils/userSettingsStorage';

function deferred<T>() {
    let resolve!: (value: T) => void;
    const promise = new Promise<T>((settle) => {
        resolve = settle;
    });
    return { promise, resolve };
}

describe('preference hydration intent ordering', () => {
    beforeEach(async () => {
        localStorage.clear();
        vi.restoreAllMocks();
        await i18n.changeLanguage('en');
    });

    it('does not let late server hydration replace newer theme or language intent', async () => {
        const hydration = deferred<{ theme: 'dark'; language: 'en' }>();
        vi.spyOn(preferencesApi, 'get').mockReturnValueOnce(hydration.promise);
        vi.spyOn(preferencesApi, 'update').mockResolvedValue({ theme: 'light', language: 'cs' });

        const hydrationPromise = syncPreferencesFromServer();
        await saveThemeToServer('light');
        await i18n.changeLanguage('cs');
        await saveLanguageToServer('cs');

        hydration.resolve({ theme: 'dark', language: 'en' });
        await hydrationPromise;

        expect(getLocalTheme()).toBe('light');
        expect(localStorage.getItem(LANGUAGE_KEY)).toBe('cs');
        expect(i18n.language).toBe('cs');
    });

    it('waits for i18nInitPromise before applying server language preferences on cold boot', async () => {
        const initGate = deferred<void>();
        const changeLanguageMock = vi.fn().mockResolvedValue(undefined);
        const fakeI18n = {
            language: 'en',
            changeLanguage: changeLanguageMock,
        };

        vi.resetModules();
        vi.doMock('@/i18n', () => ({
            default: fakeI18n,
            activateLanguage: vi.fn(),
            i18nInitPromise: initGate.promise,
        }));

        try {
            const { preferencesApi: freshPreferencesApi } = await import('@/services/preferencesApi');
            const { syncPreferencesFromServer: freshSync } = await import('@/utils/userSettingsStorage');
            vi.spyOn(freshPreferencesApi, 'get').mockResolvedValueOnce({ theme: 'dark', language: 'cs' });

            const syncPromise = freshSync();
            await Promise.resolve();
            await Promise.resolve();

            // Must NOT invoke changeLanguage before cold-boot i18nInitPromise settles.
            expect(changeLanguageMock).not.toHaveBeenCalled();

            initGate.resolve();
            await syncPromise;

            expect(changeLanguageMock).toHaveBeenCalledExactlyOnceWith('cs');
            expect(localStorage.getItem(LANGUAGE_KEY)).toBe('cs');
        } finally {
            vi.doUnmock('@/i18n');
            vi.resetModules();
        }
    });
});
