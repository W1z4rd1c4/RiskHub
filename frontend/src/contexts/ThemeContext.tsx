/**
 * Theme context with server sync and multi-tab support.
 */
import { createContext, useCallback, useContext, useMemo, useState, useEffect, type ReactNode } from 'react';
import { useAuth } from '@/contexts/AuthContext';
import {
    getLocalTheme,
    markThemeIntent,
    saveThemeToServer,
    THEME_KEY,
} from '@/utils/userSettingsStorage';
import { useLatestPreferenceSync, type PreferenceSyncStatus } from '@/hooks/useLatestPreferenceSync';

export type Theme = 'dark' | 'light' | 'riskhub';

interface ThemeContextType {
    theme: Theme;
    setTheme: (theme: Theme) => void;
    syncStatus: PreferenceSyncStatus;
    retryThemeSync: () => void;
    revertTheme: () => void;
}

const THEME_DOM: Record<Theme, { rootClass: string; colorScheme: 'light' | 'dark' }> = {
    riskhub: { rootClass: 'theme-riskhub', colorScheme: 'dark' },
    dark: { rootClass: 'theme-dark', colorScheme: 'dark' },
    light: { rootClass: 'theme-light', colorScheme: 'light' },
};

/**
 * The native browser chrome colour (`<meta name="theme-color">`) follows the
 * active theme's `--background` token (audit §4.2, DS-05: no hex UI colours),
 * read after the root class switch. `null` when no theme stylesheet is loaded.
 */
function backgroundTokenColor(root: HTMLElement): string | null {
    const value = getComputedStyle(root).getPropertyValue('--background').trim();
    return value ? `hsl(${value})` : null;
}

const ThemeContext = createContext<ThemeContextType | undefined>(undefined);

const isValidTheme = (value: string | null): value is Theme =>
    value === 'light' || value === 'dark' || value === 'riskhub';

export function ThemeProvider({ children }: { children: ReactNode }) {
    const { isAuthenticated } = useAuth();

    const [theme, setThemeState] = useState<Theme>(() => {
        const stored = getLocalTheme();
        return isValidTheme(stored) ? stored : 'riskhub';
    });
    const applyTheme = useCallback((value: Theme) => {
        setThemeState(value);
        localStorage.setItem(THEME_KEY, value);
    }, []);
    const {
        status: syncStatus,
        sync: syncTheme,
        retry: retryThemeSync,
        revert: revertTheme,
        acknowledgeExternalValue,
    } = useLatestPreferenceSync({
        initialValue: theme,
        save: saveThemeToServer,
        applyLocal: applyTheme,
    });

    // Keep application tokens and native browser chrome on the same theme.
    useEffect(() => {
        const root = document.documentElement;
        const themeDom = THEME_DOM[theme];
        const themeColorMeta = document.head.querySelector<HTMLMetaElement>('meta[name="theme-color"]');

        root.classList.remove('theme-light', 'theme-dark', 'theme-riskhub');
        root.classList.add(themeDom.rootClass);
        root.style.colorScheme = themeDom.colorScheme;
        const themeColor = themeColorMeta ? backgroundTokenColor(root) : null;
        if (themeColorMeta && themeColor) {
            themeColorMeta.content = themeColor;
        }
    }, [theme]);

    // Listen for storage changes (multi-tab sync)
    useEffect(() => {
        const handleStorageChange = (e: StorageEvent) => {
            if (e.key === THEME_KEY && e.newValue && isValidTheme(e.newValue)) {
                setThemeState(e.newValue);
                acknowledgeExternalValue(e.newValue);
            }
        };
        window.addEventListener('storage', handleStorageChange);
        return () => window.removeEventListener('storage', handleStorageChange);
    }, [acknowledgeExternalValue]);

    // Re-read theme when auth state changes (login/logout triggers sync)
    useEffect(() => {
        const stored = getLocalTheme();
        if (isValidTheme(stored) && stored !== theme) {
            setThemeState(stored);
        }
    }, [isAuthenticated, theme]);

    const setTheme = useCallback((newTheme: Theme) => {
        markThemeIntent();
        if (isAuthenticated) {
            syncTheme(newTheme);
        } else {
            applyTheme(newTheme);
        }
    }, [applyTheme, isAuthenticated, syncTheme]);

    const value = useMemo<ThemeContextType>(() => ({
        theme,
        setTheme,
        syncStatus,
        retryThemeSync,
        revertTheme,
    }), [revertTheme, retryThemeSync, setTheme, syncStatus, theme]);

    return (
        <ThemeContext.Provider value={value}>
            {children}
        </ThemeContext.Provider>
    );
}

export function useTheme(): ThemeContextType {
    const context = useContext(ThemeContext);
    if (context === undefined) {
        throw new Error('useTheme must be used within a ThemeProvider');
    }
    return context;
}
