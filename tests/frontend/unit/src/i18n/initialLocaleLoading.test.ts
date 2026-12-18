describe('initial locale loading', () => {
    it('initializes the Vitest singleton without scheduling locale chunk loads', async () => {
        localStorage.setItem('riskhub-language', 'en');
        vi.resetModules();

        const { default: i18n } = await import('@/i18n');

        expect(i18n.hasResourceBundle('en', 'common')).toBe(true);
        expect(i18n.hasResourceBundle('cs', 'common')).toBe(true);
    });

    it('asks the configured backend for Czech only when Czech is detected', async () => {
        localStorage.setItem('riskhub-language', 'cs');
        vi.resetModules();

        const { default: i18n } = await import('@/i18n');
        const requestedLanguages: string[] = [];
        const services = i18n.services as {
            backendConnector: { backend: { read: (language: string, namespace: string, callback: (error: Error | null, data?: Record<string, unknown>) => void) => void } };
            languageUtils: { toResolveHierarchy: (language: string) => string[] };
        };
        const backend = services.backendConnector.backend;

        const hierarchy = services.languageUtils.toResolveHierarchy('cs');
        await Promise.all(hierarchy.map((language) => new Promise<void>((resolve, reject) => {
            requestedLanguages.push(language);
            backend.read(language, 'common', (error) => {
                if (error) reject(error);
                else resolve();
            });
        })));

        expect(requestedLanguages).toEqual(['cs']);
        expect(services.languageUtils.toResolveHierarchy('cs-CZ')).not.toContain('en');
        expect(services.languageUtils.toResolveHierarchy('cs_CZ')).not.toContain('en');
        expect(services.languageUtils.toResolveHierarchy('en')).toEqual(['en']);
        expect(services.languageUtils.toResolveHierarchy('de')).toEqual(['en']);
    });

    it('evicts a rejected locale import so the next activation invokes a fresh loader', async () => {
        localStorage.setItem('riskhub-language', 'en');
        vi.resetModules();

        const { createRetryableLocaleLoader } = await import('@/i18n');
        const czechResources = { resources: { common: { ready: 'Ano' } } };
        const importCzech = vi.fn<() => Promise<typeof czechResources>>()
            .mockRejectedValueOnce(new Error('chunk download failed'))
            .mockResolvedValueOnce(czechResources);
        const loadLocale = createRetryableLocaleLoader({
            en: vi.fn<() => Promise<typeof czechResources>>().mockResolvedValue({ resources: { common: { ready: 'Yes' } } }),
            cs: importCzech,
        });

        await expect(loadLocale('cs')).rejects.toThrow('chunk download failed');
        await expect(loadLocale('cs')).resolves.toBe(czechResources);
        expect(importCzech).toHaveBeenCalledTimes(2);
    });

    it('turns real i18next backend callback errors into retryable activation failures', async () => {
        localStorage.setItem('riskhub-language', 'en');
        vi.resetModules();

        const {
            activateLanguage,
            createDynamicLocaleBackend,
            createRetryableLocaleLoader,
            default: i18n,
        } = await import('@/i18n');
        const localeError = new Error('chunk download failed');
        const czechResources = { resources: { common: { ready: 'Ano' } } };
        const importCzech = vi.fn<() => Promise<typeof czechResources>>()
            .mockRejectedValueOnce(localeError)
            .mockRejectedValueOnce(localeError)
            .mockResolvedValueOnce(czechResources);
        const loadLocale = createRetryableLocaleLoader({
            en: vi.fn<() => Promise<typeof czechResources>>().mockResolvedValue({ resources: { common: { ready: 'Yes' } } }),
            cs: importCzech,
        });
        const instance = i18n.createInstance();
        await instance
            .use(createDynamicLocaleBackend(loadLocale))
            .init({
                lng: 'en',
                fallbackLng: false,
                supportedLngs: ['en', 'cs'],
                defaultNS: 'common',
                ns: ['common'],
                partialBundledLanguages: true,
                resources: { en: { common: { ready: 'Yes' } } },
            });

        let nativeCallbackError: unknown;
        await expect(instance.loadLanguages('cs', (error) => {
            nativeCallbackError = error;
        })).resolves.toBeUndefined();
        expect(nativeCallbackError).toEqual(expect.arrayContaining([localeError]));
        expect(instance.language).toBe('en');

        await expect(activateLanguage(instance, 'cs')).rejects.toThrow('chunk download failed');
        expect(instance.language).toBe('en');
        expect(instance.hasResourceBundle('cs', 'common')).toBe(false);

        await expect(activateLanguage(instance, 'cs')).resolves.toBeUndefined();
        expect(instance.language).toBe('cs');
        expect(instance.t('ready', { defaultValue: 'ready' })).toBe('Ano');
        expect(importCzech).toHaveBeenCalledTimes(3);
    });

    it('loads through the dynamic backend without an i18next deprecation warning', async () => {
        localStorage.setItem('riskhub-language', 'en');
        vi.resetModules();

        const { createDynamicLocaleBackend, default: i18n } = await import('@/i18n');
        const warnings: unknown[][] = [];
        const instance = i18n.createInstance();
        await instance
            .use({
                type: 'logger',
                log: () => undefined,
                warn: (args: unknown[]) => { warnings.push(args); },
                error: (args: unknown[]) => { warnings.push(args); },
            })
            .use(createDynamicLocaleBackend(() => Promise.resolve({ resources: { common: { ready: 'Ano' } } })))
            .init({
                debug: true,
                lng: 'cs',
                fallbackLng: false,
                supportedLngs: ['en', 'cs'],
                defaultNS: 'common',
                ns: ['common'],
            });

        expect(instance.t('ready', { defaultValue: 'missing' })).toBe('Ano');
        expect(warnings.flat().join('\n')).not.toMatch(/DEPRECATED/);
    });

    it('detects Czech synchronously on cold boot without loading English boot resources', async () => {
        const testGlobal = globalThis as typeof globalThis & { __RISKHUB_TEST_I18N_RESOURCES__?: unknown };
        const savedTestResources = testGlobal.__RISKHUB_TEST_I18N_RESOURCES__;
        delete testGlobal.__RISKHUB_TEST_I18N_RESOURCES__;
        localStorage.setItem('riskhub-language', 'cs');
        vi.resetModules();

        try {
            const { default: i18n, i18nInitPromise, INITIAL_NAMESPACES } = await import('@/i18n');

            // Synchronous detection before async locale chunks settle.
            expect(i18n.options.initAsync).toBe(false);
            expect(i18n.language).toBe('cs');

            await i18nInitPromise;

            for (const ns of INITIAL_NAMESPACES) {
                expect(i18n.hasResourceBundle('cs', ns)).toBe(true);
                expect(i18n.hasResourceBundle('en', ns)).toBe(false);
            }
            const backendState = (
                i18n.services as { backendConnector: { state: Record<string, number> } }
            ).backendConnector.state;
            expect(Object.keys(backendState).filter((key) => key.startsWith('en|'))).toEqual([]);
        } finally {
            testGlobal.__RISKHUB_TEST_I18N_RESOURCES__ = savedTestResources;
            vi.resetModules();
        }
    });
});
