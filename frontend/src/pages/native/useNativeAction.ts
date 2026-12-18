import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { NativeAuthError, type NativeErrorKind } from '@/services/nativeAuthApi';
import {
    clearAuthenticatedSession,
    getSessionOwnershipSnapshot,
    isSessionOwnershipCurrent,
    subscribeSessionSnapshot,
    type SessionOwnershipSnapshot,
} from '@/services/session';

function didSwitchAwayFromAuthenticatedPrincipal(
    previous: SessionOwnershipSnapshot,
    next: SessionOwnershipSnapshot,
): boolean {
    return previous.principalId !== null && previous.principalId !== next.principalId;
}

function isActionOwnerStillValid(startOwner: SessionOwnershipSnapshot): boolean {
    if (startOwner.principalId === null) {
        return true;
    }
    return isSessionOwnershipCurrent(startOwner);
}

/** Restricted authentication work never enters the query cache or survives its owner. */
export function useNativeAction(onInvalidated: () => void = () => undefined) {
    const owner = useRef(getSessionOwnershipSnapshot());
    const completing = useRef(false);
    const flight = useRef<AbortController | null>(null);
    const invalidated = useRef(onInvalidated);
    useLayoutEffect(() => {
        invalidated.current = onInvalidated;
    }, [onInvalidated]);
    const [pending, setPending] = useState(false);
    const [error, setError] = useState<NativeErrorKind | 'expired' | null>(null);
    const cancel = useCallback(() => {
        flight.current?.abort();
        flight.current = null;
        setPending(false);
        setError(null);
    }, []);
    useEffect(() => {
        owner.current = getSessionOwnershipSnapshot();
        const unsubscribe = subscribeSessionSnapshot(() => {
            const nextOwner = getSessionOwnershipSnapshot();
            if (!isSessionOwnershipCurrent(owner.current)) {
                const previousOwner = owner.current;
                owner.current = nextOwner;
                if (completing.current || !didSwitchAwayFromAuthenticatedPrincipal(previousOwner, nextOwner)) {
                    return;
                }
                cancel();
                invalidated.current();
            }
        });
        return () => { unsubscribe(); flight.current?.abort(); flight.current = null; };
    }, [cancel]);
    const run = async <T,>(
        request: (signal: AbortSignal) => Promise<T>,
        success: (value: T) => void,
        failure?: (kind: NativeErrorKind) => void,
    ) => {
        if (flight.current) return;
        const controller = new AbortController();
        const startOwner = getSessionOwnershipSnapshot();
        flight.current = controller;
        setPending(true);
        setError(null);
        try {
            const value = await request(controller.signal);
            if (!controller.signal.aborted && isActionOwnerStillValid(startOwner)) success(value);
        } catch (cause) {
            if (!controller.signal.aborted && isActionOwnerStillValid(startOwner)) {
                const kind = cause instanceof NativeAuthError ? cause.kind : 'uncertain';
                setError(kind);
                failure?.(kind);
            }
        } finally {
            if (flight.current === controller) { flight.current = null; setPending(false); }
        }
    };
    // Expected credential completion clears protected state while display-once codes
    // remain in this public flow. Any later owner change still discards the flow.
    const clearSession = () => {
        completing.current = true;
        try { clearAuthenticatedSession({ clearBootstrap: true, clearRefreshHint: true }); }
        finally { completing.current = false; }
    };
    return { pending, error, setError, cancel, run, clearSession };
}
