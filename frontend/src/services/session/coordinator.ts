import type { TokenResponse } from '@/services/authApi';
import { authApi } from '@/services/authApi';
import { sanitizeReturnTo } from '@/services/authRedirect';
import { isAuthUnavailableError } from '@/services/authRequest';

import {
    clearRefreshSessionHint,
    hasRefreshSessionHint,
    isExplicitLogoutSuppressed,
} from './sessionStorage';
import { getSessionSnapshot, setSessionSnapshot } from './store';
import type { SessionBootstrapError } from './types';

// Module-scope state -- preserved from sso.ts and bootstrap.ts.
// Single-flight refresh and bootstrap cache semantics depend on these references.
export interface SessionOwnershipSnapshot {
    generation: number;
    principalId: number | null;
}

let sessionGeneration = 0;
let sessionInvalidationSeq = 0;
let refreshInFlight: {
    owner: SessionOwnershipSnapshot;
    promise: Promise<string | null>;
} | null = null;
let lastRefreshFailureAt = 0;
let lastRefreshFailureGeneration: number | null = null;
const REFRESH_FAILURE_COOLDOWN_MS = 1_000;
const AUTH_REFRESH_LOCK_NAME = 'riskhub-auth-refresh';
const AUTH_REFRESH_CHANNEL_NAME = 'riskhub-auth-refresh';
const AUTH_REFRESH_LOCK_STORAGE_KEY = 'riskhub_auth_refresh_lock';
const FALLBACK_LOCK_TTL_MS = 15_000;
const FALLBACK_LOCK_WAIT_MS = 5_000;
const PEER_REFRESH_REUSE_WINDOW_MS = 5_000;

const tabId = typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID()
    : `tab-${Date.now()}-${Math.random().toString(36).slice(2)}`;

const fallbackLockWaiters = new Set<() => void>();

type RefreshBroadcastMessage =
    | {
        type: 'refresh_succeeded';
        sourceTabId: string;
        completedAt: number;
        session: TokenResponse;
    }
    | {
        type: 'refresh_settled';
        sourceTabId: string;
        completedAt: number;
    };

function isRecord(value: unknown): value is Record<string, unknown> {
    return typeof value === 'object' && value !== null;
}

function isValidPeerTokenResponse(value: unknown): value is TokenResponse {
    if (!isRecord(value)) return false;
    if (typeof value.access_token !== 'string' || value.access_token.length === 0) return false;
    if (typeof value.token_type !== 'string') return false;
    if (!isRecord(value.user)) return false;
    return typeof value.user.id === 'number' && typeof value.user.email === 'string';
}

function parseRefreshBroadcastMessage(data: unknown): RefreshBroadcastMessage | null {
    if (!isRecord(data)) return null;
    if (typeof data.sourceTabId !== 'string' || data.sourceTabId === tabId) return null;
    if (typeof data.completedAt !== 'number') return null;
    if (data.type === 'refresh_settled') {
        return {
            type: 'refresh_settled',
            sourceTabId: data.sourceTabId,
            completedAt: data.completedAt,
        };
    }
    if (data.type === 'refresh_succeeded' && isValidPeerTokenResponse(data.session)) {
        return {
            type: 'refresh_succeeded',
            sourceTabId: data.sourceTabId,
            completedAt: data.completedAt,
            session: data.session,
        };
    }
    return null;
}

function notifyFallbackLockWaiters(): void {
    fallbackLockWaiters.forEach((wake) => wake());
}

function markSessionBoundaryInvalidated(): void {
    sessionInvalidationSeq += 1;
    notifyFallbackLockWaiters();
}

function openRefreshBroadcastChannel(
    onMessage: (message: RefreshBroadcastMessage) => void,
): BroadcastChannel | null {
    if (typeof BroadcastChannel !== 'function') {
        return null;
    }
    try {
        const channel = new BroadcastChannel(AUTH_REFRESH_CHANNEL_NAME);
        channel.onmessage = (event: MessageEvent<unknown>) => {
            const parsed = parseRefreshBroadcastMessage(event.data);
            if (parsed) {
                onMessage(parsed);
            }
        };
        return channel;
    } catch {
        return null;
    }
}

function postRefreshBroadcast(
    channel: BroadcastChannel | null,
    message: RefreshBroadcastMessage,
): void {
    if (!channel) return;
    try {
        channel.postMessage(message);
    } catch {
        // Ignore broadcast delivery failures in restricted browser environments.
    }
}

function closeRefreshBroadcastChannel(channel: BroadcastChannel | null): void {
    if (!channel) return;
    try {
        channel.onmessage = null;
        channel.close();
    } catch {
        // Ignore channel close errors.
    }
}

function readFallbackLock(): { owner: string; expiresAt: number } | null {
    if (typeof window === 'undefined' || typeof window.localStorage === 'undefined') {
        return null;
    }
    try {
        const raw = window.localStorage.getItem(AUTH_REFRESH_LOCK_STORAGE_KEY);
        if (!raw) return null;
        const parsed: unknown = JSON.parse(raw);
        if (
            isRecord(parsed)
            && typeof parsed.owner === 'string'
            && typeof parsed.expiresAt === 'number'
        ) {
            return { owner: parsed.owner, expiresAt: parsed.expiresAt };
        }
    } catch {
        // Ignore storage read/parse errors.
    }
    return null;
}

function writeFallbackLock(): boolean {
    if (typeof window === 'undefined' || typeof window.localStorage === 'undefined') {
        return false;
    }
    try {
        window.localStorage.setItem(
            AUTH_REFRESH_LOCK_STORAGE_KEY,
            JSON.stringify({
                owner: tabId,
                expiresAt: Date.now() + FALLBACK_LOCK_TTL_MS,
            }),
        );
        return true;
    } catch {
        return false;
    }
}

function releaseFallbackLock(force = false): void {
    if (typeof window === 'undefined' || typeof window.localStorage === 'undefined') {
        return;
    }
    try {
        if (force || readFallbackLock()?.owner === tabId) {
            window.localStorage.removeItem(AUTH_REFRESH_LOCK_STORAGE_KEY);
        }
    } catch {
        // Ignore storage cleanup errors.
    }
}

function waitForFallbackLockRelease(waitUntil: number): Promise<void> {
    const remainingMs = Math.max(0, Math.min(waitUntil - Date.now(), FALLBACK_LOCK_WAIT_MS));
    if (remainingMs === 0 || typeof window === 'undefined') {
        return Promise.resolve();
    }
    return new Promise<void>((resolve) => {
        let settled = false;
        const finish = () => {
            if (settled) return;
            settled = true;
            window.clearTimeout(timer);
            window.removeEventListener('storage', onStorage);
            fallbackLockWaiters.delete(finish);
            resolve();
        };
        const onStorage = (event: StorageEvent) => {
            if (event.key === null || event.key === AUTH_REFRESH_LOCK_STORAGE_KEY) {
                finish();
            }
        };
        const timer = window.setTimeout(finish, remainingMs);
        window.addEventListener('storage', onStorage);
        fallbackLockWaiters.add(finish);
    });
}

async function withFallbackStorageLock<T>(
    operation: () => Promise<T>,
    shouldStopWaiting: () => boolean,
): Promise<T> {
    if (typeof window === 'undefined' || typeof window.localStorage === 'undefined') {
        return operation();
    }

    const deadline = Date.now() + FALLBACK_LOCK_WAIT_MS;
    while (!shouldStopWaiting()) {
        const existing = readFallbackLock();
        if (!existing || existing.owner === tabId || existing.expiresAt <= Date.now()) {
            break;
        }
        const waitUntil = Math.min(existing.expiresAt, deadline);
        if (waitUntil <= Date.now()) {
            break;
        }
        await waitForFallbackLockRelease(waitUntil);
    }

    if (shouldStopWaiting()) {
        return operation();
    }

    const acquired = writeFallbackLock();
    try {
        return await operation();
    } finally {
        if (acquired) {
            releaseFallbackLock();
        }
    }
}

async function withCrossTabRefreshLock<T>(
    operation: () => Promise<T>,
    shouldStopWaiting: () => boolean,
): Promise<T> {
    const locks = typeof navigator !== 'undefined' ? navigator.locks : undefined;
    if (locks && typeof locks.request === 'function') {
        let entered = false;
        try {
            return await locks.request(AUTH_REFRESH_LOCK_NAME, async () => {
                entered = true;
                return operation();
            });
        } catch (error) {
            if (entered) {
                throw error;
            }
            // Fall back cleanly if the environment blocks Web Locks (e.g., restricted origin).
        }
    }
    return withFallbackStorageLock(operation, shouldStopWaiting);
}

type CurrentUser = Awaited<ReturnType<typeof authApi.getCurrentUser>>;
type BootstrapResult = { token: string | null; user: CurrentUser | null };

let bootstrapInFlight: {
    owner: SessionOwnershipSnapshot;
    promise: Promise<BootstrapResult>;
} | null = null;

interface ClearAuthenticatedSessionOptions {
    clearBootstrap?: boolean;
    clearRefreshHint?: boolean;
}

interface ApplyAnonymousSessionOptions {
    preserveLogoutError?: boolean;
}

export type SessionUser = TokenResponse['user'];

export interface BootstrappedSession {
    token: string;
    user: SessionUser;
}

export interface BootstrapSession {
    token: string;
    user: CurrentUser;
}

function currentPrincipalId(): number | null {
    return getSessionSnapshot().user?.id ?? null;
}

function advanceSessionGeneration(): void {
    sessionGeneration += 1;
    markSessionBoundaryInvalidated();
}

export function getSessionOwnershipSnapshot(): SessionOwnershipSnapshot {
    return {
        generation: sessionGeneration,
        principalId: currentPrincipalId(),
    };
}

export function isSessionOwnershipCurrent(owner: SessionOwnershipSnapshot): boolean {
    return owner.generation === sessionGeneration && owner.principalId === currentPrincipalId();
}

function isSameSessionOwner(left: SessionOwnershipSnapshot, right: SessionOwnershipSnapshot): boolean {
    return left.generation === right.generation && left.principalId === right.principalId;
}

function setAuthenticatedSession(user: SessionUser, token: string, forceNewGeneration = false): void {
    const previous = getSessionSnapshot();
    if (forceNewGeneration || previous.user?.id !== user.id || !previous.token) {
        advanceSessionGeneration();
    }
    setSessionSnapshot((previous) => ({
        ...previous,
        token,
        user,
        bootstrapStatus: 'authenticated',
        bootstrapError: null,
        logoutPending: false,
        logoutErrorKey: null,
    }));
}

export function resolvePostLoginRedirect(response: TokenResponse, fallbackReturnTo: string = '/'): string {
    return sanitizeReturnTo(response.post_login_redirect_to ?? fallbackReturnTo);
}

export function syncAuthenticatedToken(token: string | null): void {
    if (token) {
        if (getSessionSnapshot().token !== token) {
            advanceSessionGeneration();
        }
        setSessionSnapshot((previous) => ({
            ...previous,
            token,
            user: previous.token === token ? previous.user : null,
            bootstrapStatus: previous.token === token && previous.user ? 'authenticated' : 'loading',
            bootstrapError: null,
        }));
        return;
    }
    applyAnonymousSession();
}

export function applyBootstrappedSession(session: BootstrappedSession): void {
    setAuthenticatedSession(session.user, session.token);
}

export function applyAnonymousSession(options: ApplyAnonymousSessionOptions = {}): void {
    const { preserveLogoutError = false } = options;
    if (getSessionSnapshot().token || getSessionSnapshot().user) {
        advanceSessionGeneration();
    } else {
        markSessionBoundaryInvalidated();
    }
    setSessionSnapshot((previous) => ({
        ...previous,
        token: null,
        user: null,
        bootstrapStatus: 'anonymous',
        bootstrapError: null,
        logoutPending: false,
        logoutErrorKey: preserveLogoutError ? previous.logoutErrorKey : null,
    }));
}

export function applyBootstrapError(error: SessionBootstrapError): void {
    if (getSessionSnapshot().token || getSessionSnapshot().user) {
        advanceSessionGeneration();
    }
    setSessionSnapshot((previous) => ({
        ...previous,
        token: null,
        user: null,
        bootstrapStatus: error ? 'error' : 'anonymous',
        bootstrapError: error,
        logoutPending: false,
        logoutErrorKey: null,
    }));
}

export function setLogoutPendingState(pending: boolean): void {
    setSessionSnapshot((previous) => ({
        ...previous,
        logoutPending: pending,
        logoutErrorKey: pending ? null : previous.logoutErrorKey,
    }));
}

export function setLogoutErrorState(errorKey: string | null): void {
    setSessionSnapshot((previous) => ({
        ...previous,
        logoutPending: false,
        logoutErrorKey: errorKey,
    }));
}

export function clearAuthenticatedSession(options: ClearAuthenticatedSessionOptions = {}): void {
    const {
        clearBootstrap = true,
        clearRefreshHint = false,
    } = options;

    const current = getSessionSnapshot();
    const nextBootstrapStatus = clearBootstrap || current.token === null ? 'anonymous' : 'loading';
    if (current.token || current.user) {
        advanceSessionGeneration();
    } else {
        markSessionBoundaryInvalidated();
    }
    setSessionSnapshot((previous) => ({
        ...previous,
        token: null,
        user: null,
        bootstrapStatus: nextBootstrapStatus,
        bootstrapError: null,
        logoutPending: false,
        logoutErrorKey: null,
    }));
    if (clearRefreshHint) {
        clearRefreshSessionHint();
    }
}

export function applyAuthenticatedSession(response: TokenResponse, fallbackReturnTo: string = '/'): string {
    setAuthenticatedSession(response.user, response.access_token, true);
    return resolvePostLoginRedirect(response, fallbackReturnTo);
}

export function clearBootstrapSession(): void {
    if (getSessionSnapshot().user) {
        advanceSessionGeneration();
    }
    setSessionSnapshot((previous) => ({
        ...previous,
        user: null,
        bootstrapStatus: previous.token ? 'loading' : 'anonymous',
        bootstrapError: null,
    }));
}

export function setBootstrapSession(session: BootstrapSession): void {
    const previous = getSessionSnapshot();
    if (previous.user?.id !== session.user.id || previous.token !== session.token) {
        advanceSessionGeneration();
    }
    setSessionSnapshot((previous) => ({
        ...previous,
        token: session.token,
        user: session.user,
        bootstrapStatus: 'authenticated',
        bootstrapError: null,
        logoutPending: false,
        logoutErrorKey: null,
    }));
}

function clearBootstrapSessionIfOwned(owner: SessionOwnershipSnapshot): void {
    if (isSessionOwnershipCurrent(owner)) {
        clearBootstrapSession();
    }
}

async function runBootstrapAuthSession(initialOwner: SessionOwnershipSnapshot): Promise<BootstrapResult> {
    let owner = initialOwner;
    if (isExplicitLogoutSuppressed()) {
        clearBootstrapSessionIfOwned(owner);
        return { token: null, user: null };
    }

    const snapshot = getSessionSnapshot();
    let token = snapshot.token;
    let usedRefresh = false;

    if (!token) {
        if (!hasRefreshSessionHint()) {
            clearBootstrapSessionIfOwned(owner);
            return { token: null, user: null };
        }
        token = await trySilentSessionRefresh(owner);
        usedRefresh = true;
        if (token) {
            const refreshedSnapshot = getSessionSnapshot();
            if (refreshedSnapshot.token !== token || !refreshedSnapshot.user) {
                return { token: null, user: null };
            }
            owner = getSessionOwnershipSnapshot();
        }
    }

    if (!isSessionOwnershipCurrent(owner)) {
        return { token: null, user: null };
    }
    if (!token) {
        clearBootstrapSessionIfOwned(owner);
        return { token: null, user: null };
    }

    const cachedSnapshot = getSessionSnapshot();
    const cachedUser = cachedSnapshot.token === token ? cachedSnapshot.user : null;
    if (cachedUser) {
        if (isExplicitLogoutSuppressed()) {
            clearBootstrapSessionIfOwned(owner);
            return { token: null, user: null };
        }
        return { token, user: cachedUser };
    }

    try {
        const user = await authApi.getCurrentUser(token);
        if (!isSessionOwnershipCurrent(owner)) {
            return { token: null, user: null };
        }
        if (isExplicitLogoutSuppressed()) {
            clearBootstrapSessionIfOwned(owner);
            return { token: null, user: null };
        }
        return { token, user };
    } catch (error) {
        if (!isSessionOwnershipCurrent(owner)) {
            return { token: null, user: null };
        }
        if (usedRefresh || isAuthUnavailableError(error)) {
            clearBootstrapSessionIfOwned(owner);
            throw error;
        }
    }

    const refreshedToken = await trySilentSessionRefresh(owner);
    if (refreshedToken) {
        const refreshedSnapshot = getSessionSnapshot();
        if (refreshedSnapshot.token !== refreshedToken || !refreshedSnapshot.user) {
            return { token: null, user: null };
        }
        owner = getSessionOwnershipSnapshot();
        if (isExplicitLogoutSuppressed()) {
            clearBootstrapSessionIfOwned(owner);
            return { token: null, user: null };
        }
        return { token: refreshedToken, user: refreshedSnapshot.user };
    }
    if (!isSessionOwnershipCurrent(owner)) {
        return { token: null, user: null };
    }
    clearBootstrapSessionIfOwned(owner);
    return { token: null, user: null };
}

export function bootstrapAuthSession(): Promise<BootstrapResult> {
    const owner = getSessionOwnershipSnapshot();
    if (bootstrapInFlight && isSameSessionOwner(bootstrapInFlight.owner, owner)) {
        return bootstrapInFlight.promise;
    }

    const promise = runBootstrapAuthSession(owner).finally(() => {
        if (bootstrapInFlight?.promise === promise) {
            bootstrapInFlight = null;
        }
    });
    bootstrapInFlight = { owner, promise };
    return promise;
}

export async function trySilentSessionRefresh(
    owner: SessionOwnershipSnapshot = getSessionOwnershipSnapshot(),
): Promise<string | null> {
    if (isExplicitLogoutSuppressed()) {
        return null;
    }
    if (!isSessionOwnershipCurrent(owner)) {
        return null;
    }
    if (
        !refreshInFlight
        && lastRefreshFailureGeneration === owner.generation
        && lastRefreshFailureAt > 0
        && Date.now() - lastRefreshFailureAt < REFRESH_FAILURE_COOLDOWN_MS
    ) {
        return null;
    }

    if (refreshInFlight) {
        if (
            refreshInFlight.owner.generation === owner.generation
            && refreshInFlight.owner.principalId === owner.principalId
        ) {
            return refreshInFlight.promise;
        }

        try {
            await refreshInFlight.promise;
        } catch {
            // A different owner's failed refresh cannot determine the current
            // owner's outcome. Recheck ownership, then start the current flight.
        }
        return isSessionOwnershipCurrent(owner) ? trySilentSessionRefresh(owner) : null;
    }

    const promise = runSilentSessionRefreshAttempt(owner).finally(() => {
        if (refreshInFlight?.promise === promise) {
            refreshInFlight = null;
        }
    });
    refreshInFlight = { owner, promise };
    return promise;
}

async function runSilentSessionRefreshAttempt(owner: SessionOwnershipSnapshot): Promise<string | null> {
    if (isExplicitLogoutSuppressed() || !isSessionOwnershipCurrent(owner)) {
        return null;
    }

    const attemptStartedAt = Date.now();
    let receivedPeerRefresh: {
        session: TokenResponse;
        completedAt: number;
        invalidationSeq: number;
    } | null = null;

    const isReusablePeerRefresh = (): boolean => {
        if (!receivedPeerRefresh) return false;
        if (isExplicitLogoutSuppressed() || !isSessionOwnershipCurrent(owner)) return false;
        if (receivedPeerRefresh.invalidationSeq !== sessionInvalidationSeq) return false;
        const isFresh = (
            receivedPeerRefresh.completedAt >= attemptStartedAt - PEER_REFRESH_REUSE_WINDOW_MS
            && Date.now() - receivedPeerRefresh.completedAt <= PEER_REFRESH_REUSE_WINDOW_MS
        );
        if (!isFresh) return false;
        if (owner.principalId !== null && receivedPeerRefresh.session.user.id !== owner.principalId) {
            return false;
        }
        if (getSessionSnapshot().token === receivedPeerRefresh.session.access_token) {
            return false;
        }
        return true;
    };

    const channel = openRefreshBroadcastChannel((message) => {
        if (message.type === 'refresh_succeeded') {
            receivedPeerRefresh = {
                session: message.session,
                completedAt: message.completedAt,
                invalidationSeq: sessionInvalidationSeq,
            };
        }
        notifyFallbackLockWaiters();
    });

    const shouldStopWaiting = (): boolean => (
        isExplicitLogoutSuppressed()
        || !isSessionOwnershipCurrent(owner)
        || isReusablePeerRefresh()
    );

    try {
        return await withCrossTabRefreshLock(async () => {
            if (isExplicitLogoutSuppressed() || !isSessionOwnershipCurrent(owner)) {
                return null;
            }

            const adoptReusablePeerRefresh = (): string | null => {
                if (!isReusablePeerRefresh() || !receivedPeerRefresh) {
                    return null;
                }
                const peerSession = receivedPeerRefresh.session;
                lastRefreshFailureAt = 0;
                lastRefreshFailureGeneration = null;
                setAuthenticatedSession(peerSession.user, peerSession.access_token);
                return peerSession.access_token;
            };

            const adoptedBeforeRefresh = adoptReusablePeerRefresh();
            if (adoptedBeforeRefresh) {
                return adoptedBeforeRefresh;
            }

            const shouldTryRefresh = !!getSessionSnapshot().token || hasRefreshSessionHint();
            let refreshResponse: TokenResponse | null = null;
            if (shouldTryRefresh) {
                try {
                    refreshResponse = await authApi.refresh();
                } catch (error) {
                    if (!isSessionOwnershipCurrent(owner)) {
                        postRefreshBroadcast(channel, {
                            type: 'refresh_settled',
                            sourceTabId: tabId,
                            completedAt: Date.now(),
                        });
                        return null;
                    }
                    if (isAuthUnavailableError(error)) {
                        postRefreshBroadcast(channel, {
                            type: 'refresh_settled',
                            sourceTabId: tabId,
                            completedAt: Date.now(),
                        });
                        throw error;
                    }
                    const adoptedAfterRace = adoptReusablePeerRefresh();
                    if (adoptedAfterRace) {
                        return adoptedAfterRace;
                    }
                    clearRefreshSessionHint();
                }
            }
            if (!isSessionOwnershipCurrent(owner)) {
                postRefreshBroadcast(channel, {
                    type: 'refresh_settled',
                    sourceTabId: tabId,
                    completedAt: Date.now(),
                });
                return null;
            }
            if (refreshResponse?.access_token) {
                if (isExplicitLogoutSuppressed()) {
                    postRefreshBroadcast(channel, {
                        type: 'refresh_settled',
                        sourceTabId: tabId,
                        completedAt: Date.now(),
                    });
                    return null;
                }
                lastRefreshFailureAt = 0;
                lastRefreshFailureGeneration = null;
                setAuthenticatedSession(refreshResponse.user, refreshResponse.access_token);
                postRefreshBroadcast(channel, {
                    type: 'refresh_succeeded',
                    sourceTabId: tabId,
                    completedAt: Date.now(),
                    session: refreshResponse,
                });
                return refreshResponse.access_token;
            }

            postRefreshBroadcast(channel, {
                type: 'refresh_settled',
                sourceTabId: tabId,
                completedAt: Date.now(),
            });
            if (!isExplicitLogoutSuppressed()) {
                lastRefreshFailureAt = Date.now();
                lastRefreshFailureGeneration = owner.generation;
            }
            return null;
        }, shouldStopWaiting);
    } finally {
        closeRefreshBroadcastChannel(channel);
    }
}

export function __resetAuthSessionCoordinatorForTests(): void {
    bootstrapInFlight = null;
    sessionGeneration = 0;
    sessionInvalidationSeq = 0;
    notifyFallbackLockWaiters();
    fallbackLockWaiters.clear();
    releaseFallbackLock(true);
}

export function __resetBootstrapSessionCacheForTests(): void {
    clearBootstrapSession();
}

export function __resetSilentSessionRefreshForTests(): void {
    refreshInFlight = null;
    lastRefreshFailureAt = 0;
    lastRefreshFailureGeneration = null;
    notifyFallbackLockWaiters();
    fallbackLockWaiters.clear();
    releaseFallbackLock(true);
}
