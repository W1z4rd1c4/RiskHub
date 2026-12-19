import { useCallback, useEffect, useRef, useState } from 'react';
import { logError } from '@/services/logger';
import { isAbortError } from '@/services/api/requestRuntime';
import {
    getSessionOwnershipSnapshot,
    useSessionSnapshot,
    type SessionOwnershipSnapshot,
} from '@/services/session';
import { syncPreferencesFromServer } from '@/utils/userSettingsStorage';

function isSameOwnership(
    left: SessionOwnershipSnapshot | null,
    right: SessionOwnershipSnapshot | null,
): boolean {
    return (
        left !== null
        && right !== null
        && left.principalId === right.principalId
        && left.generation === right.generation
    );
}

export function usePreferenceHydration(initialReady: boolean) {
    const principalId = useSessionSnapshot().user?.id ?? null;
    const [isPreferencesHydrated, setIsPreferencesHydrated] = useState(initialReady);
    const hydrationControllerRef = useRef<AbortController | null>(null);
    const hydrationOwnerRef = useRef<SessionOwnershipSnapshot | null>(null);
    const hydrationPromiseRef = useRef<Promise<void> | null>(null);
    const hydratedOwnerRef = useRef<SessionOwnershipSnapshot | null>(null);

    useEffect(() => {
        if (
            hydrationControllerRef.current
            && hydrationOwnerRef.current?.principalId !== principalId
        ) {
            hydrationControllerRef.current.abort();
            hydrationControllerRef.current = null;
            hydrationOwnerRef.current = null;
            hydrationPromiseRef.current = null;
        }
        if (hydratedOwnerRef.current && hydratedOwnerRef.current.principalId !== principalId) {
            hydratedOwnerRef.current = null;
        }
        if (principalId === null) {
            hydratedOwnerRef.current = null;
            setIsPreferencesHydrated(true);
        }
    }, [principalId]);

    useEffect(() => {
        return () => {
            hydrationControllerRef.current?.abort();
            hydrationControllerRef.current = null;
            hydrationOwnerRef.current = null;
            hydrationPromiseRef.current = null;
        };
    }, []);

    const markPreferencesReady = useCallback((ready: boolean) => {
        if (ready && getSessionOwnershipSnapshot().principalId === null) {
            hydratedOwnerRef.current = null;
        }
        setIsPreferencesHydrated(ready);
    }, []);

    const hydratePreferences = useCallback(async () => {
        const currentOwner = getSessionOwnershipSnapshot();
        if (currentOwner.principalId === null) {
            hydratedOwnerRef.current = null;
            markPreferencesReady(true);
            return;
        }
        if (isSameOwnership(hydratedOwnerRef.current, currentOwner) && !hydrationControllerRef.current) {
            return;
        }
        if (
            hydrationControllerRef.current
            && hydrationPromiseRef.current
            && isSameOwnership(hydrationOwnerRef.current, currentOwner)
        ) {
            return hydrationPromiseRef.current;
        }

        hydrationControllerRef.current?.abort();
        const controller = new AbortController();
        hydrationControllerRef.current = controller;
        hydrationOwnerRef.current = currentOwner;
        hydratedOwnerRef.current = null;
        markPreferencesReady(false);

        const flight = (async () => {
            try {
                await syncPreferencesFromServer(controller.signal);
                if (
                    hydrationControllerRef.current === controller
                    && isSameOwnership(getSessionOwnershipSnapshot(), currentOwner)
                ) {
                    hydratedOwnerRef.current = currentOwner;
                }
            } catch (error) {
                if (!isAbortError(error)) {
                    logError('Preference hydration failed.', error);
                }
            } finally {
                if (hydrationControllerRef.current === controller) {
                    hydrationControllerRef.current = null;
                    hydrationOwnerRef.current = null;
                    hydrationPromiseRef.current = null;
                    markPreferencesReady(true);
                }
            }
        })();
        hydrationPromiseRef.current = flight;
        return flight;
    }, [markPreferencesReady]);

    return {
        isPreferencesHydrated,
        hydratePreferences,
        markPreferencesReady,
    };
}
