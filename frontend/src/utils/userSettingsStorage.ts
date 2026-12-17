/**
 * User settings storage utilities with server sync.
 * 
 * Strategy:
 * - On save: Update local immediately (responsive UI), then sync to server
 * - On login: Fetch from server and update local
 * - On logout: Clear local (guest state)
 */
import { preferencesApi, type UserPreferences, type PreferencesUpdate } from '@/services/preferencesApi';
import type { i18n as I18nInstance } from 'i18next';
import i18n, { activateLanguage, i18nInitPromise, type SupportedLanguage } from '@/i18n';
import {
    getSessionOwnershipSnapshot,
    isSessionOwnershipCurrent,
} from '@/services/session';

export const THEME_KEY = 'riskhub-theme';
export const LANGUAGE_KEY = 'riskhub-language';

let themeIntentVersion = 0;
let languageIntentVersion = 0;

function dispatchSyntheticStorageEvent(key: string, newValue: string) {
    if (typeof window === 'undefined') return;

    try {
        window.dispatchEvent(
            new StorageEvent('storage', {
                key,
                oldValue: null,
                newValue,
                storageArea: localStorage,
            }),
        );
    } catch {
        // Some environments (notably jsdom) can reject StorageEventInit.storageArea.
        // Fall back to a plain Event with the StorageEvent-like fields defined.
        const event = new Event('storage');
        Object.defineProperty(event, 'key', { value: key });
        Object.defineProperty(event, 'oldValue', { value: null });
        Object.defineProperty(event, 'newValue', { value: newValue });
        Object.defineProperty(event, 'storageArea', { value: localStorage });
        window.dispatchEvent(event);
    }
}

// ============================================================================
// Local Storage Helpers (for immediate UI response)
// ============================================================================

export function getLocalTheme(): string {
    if (typeof window === 'undefined') return 'riskhub';
    return localStorage.getItem(THEME_KEY) || 'riskhub';
}

export function setLocalTheme(theme: string): void {
    localStorage.setItem(THEME_KEY, theme);
}

export function setLocalLanguage(lang: string): void {
    localStorage.setItem(LANGUAGE_KEY, lang);
}

export function markThemeIntent(): void {
    themeIntentVersion += 1;
}

export function markLanguageIntent(): void {
    languageIntentVersion += 1;
}

/** A deliberate local selection outranks hydration that started before it. */
export async function selectLocalLanguage(
    instance: I18nInstance, language: SupportedLanguage, signal?: AbortSignal,
): Promise<void> {
    markLanguageIntent();
    await activateLanguage(instance, language, signal);
    if (!signal?.aborted) setLocalLanguage(language);
}

// ============================================================================
// Server Sync Helpers
// ============================================================================

/**
 * Fetch preferences from server and update local storage + i18n.
 * Called on login and page refresh.
 */
export async function syncPreferencesFromServer(signal?: AbortSignal): Promise<UserPreferences> {
    const hydrationThemeVersion = themeIntentVersion;
    const hydrationLanguageVersion = languageIntentVersion;
    const owner = getSessionOwnershipSnapshot();
    const prefs = await preferencesApi.get({ signal });

    if (signal?.aborted || !isSessionOwnershipCurrent(owner)) {
        throw new DOMException('The operation was aborted.', 'AbortError');
    }

    if (hydrationThemeVersion === themeIntentVersion) {
        setLocalTheme(prefs.theme);
        dispatchSyntheticStorageEvent(THEME_KEY, prefs.theme);
    }
    if (hydrationLanguageVersion === languageIntentVersion) {
        await Promise.resolve(i18nInitPromise).catch(() => undefined);
        if (signal?.aborted || !isSessionOwnershipCurrent(owner)) {
            throw new DOMException('The operation was aborted.', 'AbortError');
        }
        if (hydrationLanguageVersion === languageIntentVersion) {
            setLocalLanguage(prefs.language);
            dispatchSyntheticStorageEvent(LANGUAGE_KEY, prefs.language);
            if (i18n.language !== prefs.language) {
                void i18n.changeLanguage(prefs.language);
            }
        }
    }

    return prefs;
}

/**
 * Save theme to server and local storage.
 */
export async function saveThemeToServer(theme: string, signal?: AbortSignal): Promise<void> {
    themeIntentVersion += 1;
    setLocalTheme(theme); // Immediate local update
    await preferencesApi.update({ theme: theme as PreferencesUpdate['theme'] }, { signal });
}

/**
 * Save language to server and local storage.
 */
export async function saveLanguageToServer(lang: string, signal?: AbortSignal): Promise<void> {
    languageIntentVersion += 1;
    setLocalLanguage(lang); // Immediate local update
    await preferencesApi.update({ language: lang as PreferencesUpdate['language'] }, { signal });
}

// ============================================================================
// Logout Cleanup
// ============================================================================

/**
 * Clear local settings on logout.
 */
export function clearLocalSettings(): void {
    themeIntentVersion += 1;
    languageIntentVersion += 1;
    localStorage.removeItem(THEME_KEY);
    localStorage.removeItem(LANGUAGE_KEY);
}
