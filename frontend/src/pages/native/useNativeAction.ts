import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { NativeAuthError, type NativeErrorKind } from '@/services/nativeAuthApi';
import { clearAuthenticatedSession, getSessionOwnershipSnapshot, isSessionOwnershipCurrent, subscribeSessionSnapshot } from '@/services/session';

export interface NativeActionOptions {
    /**
     * Preserve captured page state (such as a URL fragment grant) when an initially
     * anonymous mount adopts its first authenticated session via cold-boot silent
     * refresh or inline login. Logout, principal switches, and any transition after
     * an authenticated session or explicit clear still invalidate all state.
     */
    preserveInitialSignIn?: boolean;
}

/** Restricted authentication work never enters the query cache or survives its owner. */
export function useNativeAction(
    onInvalidated: () => void = () => undefined,
    options: NativeActionOptions = {},
) {
    const preserveInitialSignIn = Boolean(options.preserveInitialSignIn);
    const initialOwner = getSessionOwnershipSnapshot();
    const owner = useRef(initialOwner);
    const canAdoptInitialSignIn = useRef(preserveInitialSignIn && initialOwner.principalId === null);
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
        const syncOwner = () => {
            if (isSessionOwnershipCurrent(owner.current)) return;
            const next = getSessionOwnershipSnapshot();
            if (completing.current) {
                owner.current = next;
                if (next.principalId !== null) canAdoptInitialSignIn.current = false;
                return;
            }
            if (canAdoptInitialSignIn.current && owner.current.principalId === null) {
                owner.current = next;
                if (next.principalId !== null) canAdoptInitialSignIn.current = false;
                return;
            }
            cancel();
            invalidated.current();
            owner.current = next;
            canAdoptInitialSignIn.current = false;
        };
        syncOwner();
        const unsubscribe = subscribeSessionSnapshot(syncOwner);
        return () => { unsubscribe(); flight.current?.abort(); flight.current = null; };
    }, [cancel]);
    const run = async <T,>(
        request: (signal: AbortSignal) => Promise<T>,
        success: (value: T) => void,
        failure?: (kind: NativeErrorKind) => void,
    ) => {
        if (flight.current) return;
        const controller = new AbortController();
        flight.current = controller;
        setPending(true);
        setError(null);
        try {
            const value = await request(controller.signal);
            if (!controller.signal.aborted && isSessionOwnershipCurrent(owner.current)) success(value);
        } catch (cause) {
            if (!controller.signal.aborted && isSessionOwnershipCurrent(owner.current)) {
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
        canAdoptInitialSignIn.current = false;
        try { clearAuthenticatedSession({ clearBootstrap: true, clearRefreshHint: true }); }
        finally { completing.current = false; }
    };
    return { pending, error, setError, cancel, run, clearSession };
}
