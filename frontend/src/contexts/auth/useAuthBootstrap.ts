import { useEffect, useRef, useState } from 'react';
import { isAuthUnavailableError } from '@/services/authRequest';
import { getAuthConfig } from '@/services/authConfig';
import {
    applyAnonymousSession,
    bootstrapAuthSession,
    applyBootstrappedSession,
    applyBootstrapError,
    getSessionOwnershipSnapshot,
    getSessionSnapshot,
    isSessionOwnershipCurrent,
} from '@/services/session';

interface UseAuthBootstrapOptions {
    token: string | null;
    hydratePreferences: () => Promise<void>;
    markPreferencesReady: (ready: boolean) => void;
}

export type AuthBootstrapPhase = 'pending' | 'ready' | 'failed';

function isSsoCallbackLocation(): boolean {
    if (typeof window === 'undefined') {
        return false;
    }
    const normalizedPath = window.location.pathname.replace(/\/+$/, '');
    return normalizedPath === '/auth/sso/callback';
}

export function useAuthBootstrap({
    token,
    hydratePreferences,
    markPreferencesReady,
}: UseAuthBootstrapOptions): AuthBootstrapPhase {
    const [phase, setPhase] = useState<AuthBootstrapPhase>('pending');
    const lastHydratedSessionRef = useRef<{ generation: number; principalId: number } | null>(null);

    useEffect(() => {
        if (!token && getSessionSnapshot().bootstrapStatus === 'error') {
            lastHydratedSessionRef.current = null;
            markPreferencesReady(true);
            setPhase('failed');
            return;
        }

        const currentSnapshot = getSessionSnapshot();
        const bootstrapOwner = getSessionOwnershipSnapshot();
        if (
            token
            && currentSnapshot.token === token
            && currentSnapshot.user !== null
            && currentSnapshot.bootstrapStatus === 'authenticated'
            && lastHydratedSessionRef.current !== null
            && lastHydratedSessionRef.current.generation === bootstrapOwner.generation
            && lastHydratedSessionRef.current.principalId === bootstrapOwner.principalId
        ) {
            setPhase('ready');
            return;
        }

        setPhase((current) => current === 'ready' ? current : 'pending');

        let isMounted = true;
        const skipSessionRefreshForSsoCallback = !token && isSsoCallbackLocation();

        const fetchCurrentUser = async () => {
            try {
                // Public configuration and session restoration do not depend on
                // one another. Start both at boot, then apply identity only after
                // configuration has established the authorization mode.
                // Skip silent refresh probing on the SSO callback path so it does
                // not race against the active SSO token exchange.
                const [configResult, sessionResult] = await Promise.allSettled([
                    getAuthConfig(),
                    skipSessionRefreshForSsoCallback
                        ? Promise.resolve({ token: null, user: null })
                        : bootstrapAuthSession(),
                ]);
                if (!isMounted) return;

                if (configResult.status === 'rejected') {
                    throw configResult.reason;
                }
                if (sessionResult.status === 'rejected') {
                    throw sessionResult.reason;
                }

                const session = sessionResult.value;
                const preserveLogoutError = getSessionSnapshot().logoutErrorKey !== null;

                if (!session.token || !session.user) {
                    if (!isSessionOwnershipCurrent(bootstrapOwner)) {
                        return;
                    }
                    lastHydratedSessionRef.current = null;
                    applyAnonymousSession({ preserveLogoutError });
                    markPreferencesReady(true);
                    setPhase('ready');
                    return;
                }

                const latestSnapshot = getSessionSnapshot();
                const matchesRefreshedSession = (
                    latestSnapshot.token === session.token
                    && latestSnapshot.user?.id === session.user.id
                );
                if (!isSessionOwnershipCurrent(bootstrapOwner) && !matchesRefreshedSession) {
                    return;
                }

                applyBootstrappedSession({ token: session.token, user: session.user });
                const sessionOwner = getSessionOwnershipSnapshot();
                if (
                    sessionOwner.principalId !== null
                    && (
                        lastHydratedSessionRef.current === null
                        || lastHydratedSessionRef.current.generation !== sessionOwner.generation
                        || lastHydratedSessionRef.current.principalId !== sessionOwner.principalId
                    )
                ) {
                    lastHydratedSessionRef.current = {
                        generation: sessionOwner.generation,
                        principalId: sessionOwner.principalId,
                    };
                    void hydratePreferences();
                }
                setPhase('ready');
            } catch (error) {
                if (isMounted) {
                    if (!isSessionOwnershipCurrent(bootstrapOwner)) {
                        return;
                    }
                    lastHydratedSessionRef.current = null;
                    const preserveLogoutError = getSessionSnapshot().logoutErrorKey !== null;
                    if (isAuthUnavailableError(error)) {
                        applyBootstrapError('service_unavailable');
                    } else {
                        applyAnonymousSession({ preserveLogoutError });
                    }
                    markPreferencesReady(true);
                    setPhase('failed');
                }
            }
        };

        void fetchCurrentUser();

        return () => {
            isMounted = false;
        };
    }, [
        hydratePreferences,
        markPreferencesReady,
        token,
    ]);

    return phase;
}
