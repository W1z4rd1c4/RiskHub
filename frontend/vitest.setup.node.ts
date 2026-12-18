import fs from 'node:fs';
import path from 'node:path';
import type { Resource, ResourceLanguage } from 'i18next';

const SUPPORTED_LOCALES = ['en', 'cs'] as const;
const I18N_CACHE_SYMBOL = Symbol.for('riskhub.vitest.i18nResources');

type CachedLocaleResources = Record<(typeof SUPPORTED_LOCALES)[number], ResourceLanguage>;

type ProcessWithI18nCache = typeof process & {
    [I18N_CACHE_SYMBOL]?: CachedLocaleResources;
};

function loadCachedTestI18nResources(): CachedLocaleResources {
    const proc = process as ProcessWithI18nCache;
    if (proc[I18N_CACHE_SYMBOL]) {
        return proc[I18N_CACHE_SYMBOL];
    }

    const localesRoot = path.resolve(import.meta.dirname, 'src', 'i18n', 'locales');
    const loaded = {} as CachedLocaleResources;

    for (const locale of SUPPORTED_LOCALES) {
        const localeDir = path.join(localesRoot, locale);
        const namespaces: ResourceLanguage = {};
        for (const entry of fs.readdirSync(localeDir, { withFileTypes: true })) {
            if (!entry.isFile() || !entry.name.endsWith('.json')) {
                continue;
            }
            const ns = entry.name.slice(0, -'.json'.length);
            namespaces[ns] = JSON.parse(
                fs.readFileSync(path.join(localeDir, entry.name), 'utf8'),
            ) as Record<string, unknown>;
        }
        loaded[locale] = namespaces;
    }

    proc[I18N_CACHE_SYMBOL] = loaded;
    return loaded;
}

export function createTestI18nResourceSnapshot(): Resource {
    const cached = loadCachedTestI18nResources();
    return {
        en: { ...cached.en },
        cs: { ...cached.cs },
    };
}

export function installLazyTestI18nResources(): void {
    Object.defineProperty(globalThis, '__RISKHUB_TEST_I18N_RESOURCES__', {
        configurable: true,
        get: () => createTestI18nResourceSnapshot(),
    });
}

installLazyTestI18nResources();
