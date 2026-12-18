import i18next from 'i18next';
import type { i18n as I18nInstance, Resource } from 'i18next';
import { initReactI18next } from 'react-i18next';
import LanguageDetector from 'i18next-browser-languagedetector';

export const SUPPORTED_LANGUAGES = ['en', 'cs'] as const;
export type SupportedLanguage = typeof SUPPORTED_LANGUAGES[number];

export const STORAGE_KEY = 'riskhub-language';

export const namespaces = [
    'common',
    'navigation',
    'dashboard',
    'risks',
    'controls',
    'kris',
    'approvals',
    'settings',
    'admin',
    'auth',
    'vendors',
    'processes',
    'assets',
    'threats',
    'ictRegisterDq',
    'ictRegisterCommittee',
    'issues',
    'errorKeys',
    'notifications',
    'layout',
    'evidence',
] as const;

export type Namespace = typeof namespaces[number];

export const INITIAL_NAMESPACES = ['common', 'auth', 'errorKeys'] as const satisfies readonly Namespace[];

export const SHELL_NAMESPACES = ['navigation', 'layout', 'notifications'] as const satisfies readonly Namespace[];

export const PROTECTED_NAMESPACES = [
    'navigation',
    'dashboard',
    'risks',
    'controls',
    'kris',
    'approvals',
    'settings',
    'admin',
    'vendors',
    'processes',
    'assets',
    'threats',
    'ictRegisterDq',
    'ictRegisterCommittee',
    'issues',
    'notifications',
    'layout',
    'evidence',
] as const satisfies readonly Namespace[];

type NamespaceJsonModule = { default: Record<string, unknown> };
type NamespaceLoader = () => Promise<NamespaceJsonModule>;

const namespaceLoaders: Record<SupportedLanguage, Record<Namespace, NamespaceLoader>> = {
    en: {
        common: () => import('./locales/en/common.json'),
        navigation: () => import('./locales/en/navigation.json'),
        dashboard: () => import('./locales/en/dashboard.json'),
        risks: () => import('./locales/en/risks.json'),
        controls: () => import('./locales/en/controls.json'),
        kris: () => import('./locales/en/kris.json'),
        approvals: () => import('./locales/en/approvals.json'),
        settings: () => import('./locales/en/settings.json'),
        admin: () => import('./locales/en/admin.json'),
        auth: () => import('./locales/en/auth.json'),
        vendors: () => import('./locales/en/vendors.json'),
        processes: () => import('./locales/en/processes.json'),
        assets: () => import('./locales/en/assets.json'),
        threats: () => import('./locales/en/threats.json'),
        ictRegisterDq: () => import('./locales/en/ictRegisterDq.json'),
        ictRegisterCommittee: () => import('./locales/en/ictRegisterCommittee.json'),
        issues: () => import('./locales/en/issues.json'),
        errorKeys: () => import('./locales/en/errorKeys.json'),
        notifications: () => import('./locales/en/notifications.json'),
        layout: () => import('./locales/en/layout.json'),
        evidence: () => import('./locales/en/evidence.json'),
    },
    cs: {
        common: () => import('./locales/cs/common.json'),
        navigation: () => import('./locales/cs/navigation.json'),
        dashboard: () => import('./locales/cs/dashboard.json'),
        risks: () => import('./locales/cs/risks.json'),
        controls: () => import('./locales/cs/controls.json'),
        kris: () => import('./locales/cs/kris.json'),
        approvals: () => import('./locales/cs/approvals.json'),
        settings: () => import('./locales/cs/settings.json'),
        admin: () => import('./locales/cs/admin.json'),
        auth: () => import('./locales/cs/auth.json'),
        vendors: () => import('./locales/cs/vendors.json'),
        processes: () => import('./locales/cs/processes.json'),
        assets: () => import('./locales/cs/assets.json'),
        threats: () => import('./locales/cs/threats.json'),
        ictRegisterDq: () => import('./locales/cs/ictRegisterDq.json'),
        ictRegisterCommittee: () => import('./locales/cs/ictRegisterCommittee.json'),
        issues: () => import('./locales/cs/issues.json'),
        errorKeys: () => import('./locales/cs/errorKeys.json'),
        notifications: () => import('./locales/cs/notifications.json'),
        layout: () => import('./locales/cs/layout.json'),
        evidence: () => import('./locales/cs/evidence.json'),
    },
};

export function normalizeSupportedLanguage(language?: string | null): SupportedLanguage {
    const baseLanguage = language?.toLowerCase().split(/[-_]/)[0];
    return baseLanguage === 'cs' ? 'cs' : 'en';
}

function fallbackLanguages(language?: string): SupportedLanguage[] {
    if (!language) return ['en'];
    const baseLanguage = language.toLowerCase().split(/[-_]/)[0];
    return SUPPORTED_LANGUAGES.includes(baseLanguage as SupportedLanguage) ? [] : ['en'];
}

export function createRetryableLocaleLoader<T>(
    loaders: Record<SupportedLanguage, () => Promise<T>>,
) {
    const promises = new Map<SupportedLanguage, Promise<T>>();

    return (language: string): Promise<T> => {
        const supportedLanguage = normalizeSupportedLanguage(language);
        const existing = promises.get(supportedLanguage);
        if (existing) return existing;

        const promise = loaders[supportedLanguage]();
        promises.set(supportedLanguage, promise);
        void promise.catch(() => {
            if (promises.get(supportedLanguage) === promise) {
                promises.delete(supportedLanguage);
            }
        });
        return promise;
    };
}

export function createDynamicLocaleBackend<T extends { resources: Record<string, unknown> }>(
    localeLoader: (language: string) => Promise<T>,
) {
    return {
        type: 'backend' as const,
        // `read(language, namespace, callback)`: i18next 27 deprecates guessing the
        // calling convention from the parameter count (debug-mode console warning).
        callbackApi: true,
        init: () => undefined,
        read: (
            language: string,
            namespace: string,
            callback: (error: Error | null, data?: Record<string, unknown>) => void,
        ) => {
            void localeLoader(language)
                .then(({ resources }) => {
                    callback(null, resources[namespace] as Record<string, unknown>);
                })
                .catch((error: unknown) => {
                    callback(error instanceof Error ? error : new Error('Locale loading failed'));
                });
        },
    };
}

function isKnownNamespace(value: string): value is Namespace {
    return (namespaces as readonly string[]).includes(value);
}

function createRetryableNamespaceLoader(
    loaders: Record<SupportedLanguage, Record<Namespace, NamespaceLoader>>,
) {
    const promises = new Map<string, Promise<Record<string, unknown>>>();

    return (language: string, namespace: string): Promise<Record<string, unknown>> => {
        const supportedLanguage = normalizeSupportedLanguage(language);
        if (!isKnownNamespace(namespace)) {
            return Promise.reject(new Error(`Unknown i18n namespace: ${namespace}`));
        }
        const cacheKey = `${supportedLanguage}|${namespace}`;
        const existing = promises.get(cacheKey);
        if (existing) return existing;

        const promise = loaders[supportedLanguage][namespace]().then((mod) => mod.default);
        promises.set(cacheKey, promise);
        void promise.catch(() => {
            if (promises.get(cacheKey) === promise) {
                promises.delete(cacheKey);
            }
        });
        return promise;
    };
}

function createDynamicNamespaceBackend(
    namespaceLoader: (language: string, namespace: string) => Promise<Record<string, unknown>>,
) {
    return {
        type: 'backend' as const,
        callbackApi: true,
        init: () => undefined,
        read: (
            language: string,
            namespace: string,
            callback: (error: Error | null, data?: Record<string, unknown>) => void,
        ) => {
            void namespaceLoader(language, namespace)
                .then((data) => {
                    callback(null, data);
                })
                .catch((error: unknown) => {
                    callback(error instanceof Error ? error : new Error('Locale loading failed'));
                });
        },
    };
}

function normalizeLocaleError(error: unknown): Error | null {
    if (!error || (Array.isArray(error) && error.length === 0)) return null;
    if (error instanceof Error) return error;
    if (Array.isArray(error)) {
        return error.find((item): item is Error => item instanceof Error)
            ?? new Error(error.map(String).join(', '));
    }
    return new Error(String(error));
}

function waitForI18nextCallback(
    start: (callback: (error: unknown) => void) => Promise<unknown>,
): Promise<void> {
    return new Promise((resolve, reject) => {
        let settled = false;
        const settle = (error?: unknown) => {
            if (settled) return;
            settled = true;
            const normalizedError = normalizeLocaleError(error);
            if (normalizedError) reject(normalizedError);
            else resolve();
        };

        try {
            void start(settle).catch(settle);
        } catch (error) {
            settle(error);
        }
    });
}

function isRecord(value: unknown): value is Record<string, unknown> {
    return typeof value === 'object' && value !== null && !Array.isArray(value);
}

export async function activateLanguage(
    instance: Pick<I18nInstance, 'loadLanguages' | 'changeLanguage' | 'options' | 'services'>,
    language: SupportedLanguage,
    signal?: AbortSignal,
): Promise<void> {
    signal?.throwIfAborted();
    const backendConnector: unknown = instance.services.backendConnector;
    const failedLoads: Record<string, unknown> =
        isRecord(backendConnector) && isRecord(backendConnector.state)
            ? backendConnector.state
            : {};
    let hadFailedLoad = false;
    for (const [key, status] of Object.entries(failedLoads)) {
        if (key.startsWith(`${language}|`) && typeof status === 'number' && status < 0) {
            failedLoads[key] = 0;
            hadFailedLoad = true;
        }
    }
    if (hadFailedLoad && Array.isArray(instance.options.preload)) {
        instance.options.preload = instance.options.preload.filter((item) => item !== language);
    }
    await waitForI18nextCallback((callback) => instance.loadLanguages(language, callback));
    signal?.throwIfAborted();
    await waitForI18nextCallback((callback) => instance.changeLanguage(language, callback));
    signal?.throwIfAborted();
}

type TestGlobalWithI18nResources = typeof globalThis & {
    __RISKHUB_TEST_I18N_RESOURCES__?: Resource;
};

const loadNamespace = createRetryableNamespaceLoader(namespaceLoaders);
const dynamicNamespaceBackend = createDynamicNamespaceBackend(loadNamespace);
const testResources: Resource | undefined = import.meta.env.MODE === 'test'
    ? (globalThis as TestGlobalWithI18nResources).__RISKHUB_TEST_I18N_RESOURCES__
    : undefined;
const i18n = i18next.createInstance();

export const i18nInitPromise: Promise<unknown> = i18n
    .use(LanguageDetector)
    .use(dynamicNamespaceBackend)
    .use(initReactI18next)
    .init({
        fallbackLng: fallbackLanguages,
        supportedLngs: SUPPORTED_LANGUAGES,
        nonExplicitSupportedLngs: true,
        resources: testResources,
        partialBundledLanguages: testResources !== undefined,
        initAsync: false,
        defaultNS: 'common',
        ns: testResources !== undefined ? [...namespaces] : [...INITIAL_NAMESPACES],
        detection: {
            order: ['localStorage', 'navigator', 'htmlTag'],
            lookupLocalStorage: STORAGE_KEY,
            caches: ['localStorage'],
        },
        interpolation: {
            escapeValue: false,
        },
        debug: import.meta.env.DEV && import.meta.env.MODE !== 'test',
        react: {
            useSuspense: false,
        },
    });

export default i18n;
