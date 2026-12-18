import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { authApi, type TokenResponse } from '@/services/authApi';
import {
    __resetAuthSessionCoordinatorForTests,
    __resetExplicitLogoutSuppressionForTests,
    __resetSessionStoreForTests,
    __resetSilentSessionRefreshForTests,
    __setRefreshSessionHintForTests,
    applyAuthenticatedSession,
    clearAuthenticatedSession,
    clearRefreshSessionHint,
    getSessionSnapshot,
    hasRefreshSessionHint,
    setExplicitLogoutSuppressed,
    trySilentSessionRefresh,
} from '@/services/session';

function deferred<T>() {
    let resolve!: (value: T) => void;
    let reject!: (reason?: unknown) => void;
    const promise = new Promise<T>((settle, fail) => {
        resolve = settle;
        reject = fail;
    });
    return { promise, resolve, reject };
}

function makeSession(userId: number, token: string): TokenResponse {
    return {
        access_token: token,
        token_type: 'bearer',
        user: {
            id: userId,
            email: `user-${userId}@example.test`,
            name: `User ${userId}`,
            role: 'employee',
            role_display_name: 'Employee',
            permissions: [],
            effective_permissions: [],
            access_scope: 'department',
            scope_label: 'Department',
        },
    };
}

class MockBroadcastHub {
    private channels = new Map<string, Set<MockBroadcastChannel>>();

    register(channel: MockBroadcastChannel): void {
        const set = this.channels.get(channel.name) ?? new Set<MockBroadcastChannel>();
        set.add(channel);
        this.channels.set(channel.name, set);
    }

    unregister(channel: MockBroadcastChannel): void {
        this.channels.get(channel.name)?.delete(channel);
    }

    deliver(sender: MockBroadcastChannel, data: unknown): void {
        const peers = this.channels.get(sender.name);
        if (!peers) return;
        for (const peer of peers) {
            if (peer === sender || peer.closed) continue;
            peer.onmessage?.({ data } as MessageEvent<unknown>);
        }
    }
}

class MockBroadcastChannel {
    readonly name: string;
    onmessage: ((event: MessageEvent<unknown>) => void) | null = null;
    closed = false;
    private readonly hub: MockBroadcastHub;

    constructor(name: string, hub: MockBroadcastHub) {
        this.name = name;
        this.hub = hub;
        this.hub.register(this);
    }

    postMessage(data: unknown): void {
        if (this.closed) return;
        this.hub.deliver(this, data);
    }

    close(): void {
        this.closed = true;
        this.onmessage = null;
        this.hub.unregister(this);
    }
}

function createMockLockManager() {
    const queues = new Map<string, Promise<void>>();
    const requestedNames: string[] = [];

    const request = <T,>(
        name: string,
        callback: (lock: Lock | null) => Promise<T> | T,
    ): Promise<T> => {
        requestedNames.push(name);
        const prior = queues.get(name) ?? Promise.resolve();
        let release!: () => void;
        const nextGate = new Promise<void>((resolve) => {
            release = resolve;
        });
        queues.set(name, prior.then(() => nextGate));

        return prior.then(async () => {
            try {
                return await callback({ name, mode: 'exclusive' });
            } finally {
                release();
            }
        });
    };

    return { lockManager: { request } as unknown as LockManager, requestedNames };
}

describe('C-A1-03: cross-tab silent refresh serialization', () => {
    const originalLocksDescriptor = Object.getOwnPropertyDescriptor(navigator, 'locks');

    function setNavigatorLocks(locks: LockManager | undefined): void {
        Object.defineProperty(navigator, 'locks', {
            configurable: true,
            value: locks,
        });
    }

    beforeEach(() => {
        vi.restoreAllMocks();
        vi.unstubAllGlobals();
        localStorage.clear();
        clearRefreshSessionHint();
        __resetExplicitLogoutSuppressionForTests();
        __resetSessionStoreForTests();
        __resetAuthSessionCoordinatorForTests();
        __resetSilentSessionRefreshForTests();
        __setRefreshSessionHintForTests();
        setNavigatorLocks(undefined);
    });

    afterEach(() => {
        vi.restoreAllMocks();
        vi.unstubAllGlobals();
        localStorage.clear();
        clearRefreshSessionHint();
        __resetExplicitLogoutSuppressionForTests();
        __resetSessionStoreForTests();
        __resetAuthSessionCoordinatorForTests();
        __resetSilentSessionRefreshForTests();
        if (originalLocksDescriptor) {
            Object.defineProperty(navigator, 'locks', originalLocksDescriptor);
        } else {
            setNavigatorLocks(undefined);
        }
    });

    it('waits for Web Lock held by another tab and reuses its BroadcastChannel session without a duplicate POST /refresh', async () => {
        const hub = new MockBroadcastHub();
        vi.stubGlobal(
            'BroadcastChannel',
            class extends MockBroadcastChannel {
                constructor(name: string) {
                    super(name, hub);
                }
            },
        );
        const { lockManager, requestedNames } = createMockLockManager();
        setNavigatorLocks(lockManager);

        const peerHoldingLock = deferred<void>();
        const peerEntered = deferred<void>();
        const peerSession = makeSession(7, 'tab-a-fresh-token');
        const refreshSpy = vi.spyOn(authApi, 'refresh').mockResolvedValue(makeSession(7, 'should-not-run'));

        applyAuthenticatedSession(makeSession(7, 'tab-b-expired-token'));

        const peerTask = lockManager.request('riskhub-auth-refresh', async () => {
            peerEntered.resolve();
            await peerHoldingLock.promise;
            const peerChannel = new MockBroadcastChannel('riskhub-auth-refresh', hub);
            peerChannel.postMessage({
                type: 'refresh_succeeded',
                sourceTabId: 'peer-tab-a',
                completedAt: Date.now(),
                session: peerSession,
            });
            peerChannel.close();
        });

        await peerEntered.promise;
        const tabBRefresh = trySilentSessionRefresh();

        await Promise.resolve();
        expect(refreshSpy).not.toHaveBeenCalled();

        peerHoldingLock.resolve();
        await peerTask;

        await expect(tabBRefresh).resolves.toBe('tab-a-fresh-token');
        expect(refreshSpy).not.toHaveBeenCalled();
        expect(requestedNames).toEqual(['riskhub-auth-refresh', 'riskhub-auth-refresh']);
        expect(getSessionSnapshot()).toMatchObject({
            token: 'tab-a-fresh-token',
            user: { id: 7 },
            bootstrapStatus: 'authenticated',
        });
    });

    it('serializes POST /refresh strictly after a peer tab releases the Web Lock when BroadcastChannel is unavailable', async () => {
        vi.stubGlobal('BroadcastChannel', undefined);
        const { lockManager } = createMockLockManager();
        setNavigatorLocks(lockManager);

        const peerHoldingLock = deferred<void>();
        const peerEntered = deferred<void>();
        const events: string[] = [];

        const refreshSpy = vi.spyOn(authApi, 'refresh').mockImplementation(async () => {
            events.push('tab-b-refresh');
            return Promise.resolve(makeSession(8, 'tab-b-sequential-token'));
        });

        const peerTask = lockManager.request('riskhub-auth-refresh', async () => {
            events.push('peer-acquired');
            peerEntered.resolve();
            await peerHoldingLock.promise;
            events.push('peer-released');
        });

        await peerEntered.promise;
        const tabBRefresh = trySilentSessionRefresh();

        await Promise.resolve();
        expect(refreshSpy).not.toHaveBeenCalled();

        peerHoldingLock.resolve();
        await peerTask;

        await expect(tabBRefresh).resolves.toBe('tab-b-sequential-token');
        expect(refreshSpy).toHaveBeenCalledTimes(1);
        expect(events).toEqual(['peer-acquired', 'peer-released', 'tab-b-refresh']);
    });

    it('falls back to localStorage lease coordination when navigator.locks is absent and leaves no residual token or lock', async () => {
        vi.stubGlobal('BroadcastChannel', undefined);
        setNavigatorLocks(undefined);

        localStorage.setItem(
            'riskhub_auth_refresh_lock',
            JSON.stringify({ owner: 'peer-tab-fallback', expiresAt: Date.now() + 10_000 }),
        );

        const refreshSpy = vi.spyOn(authApi, 'refresh').mockResolvedValue(makeSession(9, 'fallback-token'));
        const tabBRefresh = trySilentSessionRefresh();

        await Promise.resolve();
        expect(refreshSpy).not.toHaveBeenCalled();

        localStorage.removeItem('riskhub_auth_refresh_lock');
        window.dispatchEvent(new StorageEvent('storage', { key: 'riskhub_auth_refresh_lock' }));

        await expect(tabBRefresh).resolves.toBe('fallback-token');
        expect(refreshSpy).toHaveBeenCalledTimes(1);
        expect(localStorage.getItem('riskhub_auth_refresh_lock')).toBeNull();
        expect(JSON.stringify(localStorage)).not.toContain('fallback-token');
    });

    it('ignores a peer BroadcastChannel refresh for a different principal', async () => {
        const hub = new MockBroadcastHub();
        vi.stubGlobal(
            'BroadcastChannel',
            class extends MockBroadcastChannel {
                constructor(name: string) {
                    super(name, hub);
                }
            },
        );
        const { lockManager } = createMockLockManager();
        setNavigatorLocks(lockManager);

        const peerHoldingLock = deferred<void>();
        const peerEntered = deferred<void>();
        const refreshSpy = vi.spyOn(authApi, 'refresh').mockResolvedValue(makeSession(2, 'user-2-own-token'));

        applyAuthenticatedSession(makeSession(2, 'user-2-expired-token'));

        const peerTask = lockManager.request('riskhub-auth-refresh', async () => {
            peerEntered.resolve();
            await peerHoldingLock.promise;
            const peerChannel = new MockBroadcastChannel('riskhub-auth-refresh', hub);
            peerChannel.postMessage({
                type: 'refresh_succeeded',
                sourceTabId: 'peer-tab-user-1',
                completedAt: Date.now(),
                session: makeSession(1, 'user-1-token'),
            });
            peerChannel.close();
        });

        await peerEntered.promise;
        const tabBRefresh = trySilentSessionRefresh();
        peerHoldingLock.resolve();
        await peerTask;

        await expect(tabBRefresh).resolves.toBe('user-2-own-token');
        expect(refreshSpy).toHaveBeenCalledTimes(1);
        expect(getSessionSnapshot()).toMatchObject({
            token: 'user-2-own-token',
            user: { id: 2 },
        });
    });

    it('discards a peer BroadcastChannel refresh if this tab logs out while waiting for the lock', async () => {
        const hub = new MockBroadcastHub();
        vi.stubGlobal(
            'BroadcastChannel',
            class extends MockBroadcastChannel {
                constructor(name: string) {
                    super(name, hub);
                }
            },
        );
        const { lockManager } = createMockLockManager();
        setNavigatorLocks(lockManager);

        const peerHoldingLock = deferred<void>();
        const peerEntered = deferred<void>();
        const refreshSpy = vi.spyOn(authApi, 'refresh').mockResolvedValue(makeSession(7, 'unexpected'));

        applyAuthenticatedSession(makeSession(7, 'tab-b-token'));

        const peerTask = lockManager.request('riskhub-auth-refresh', async () => {
            peerEntered.resolve();
            await peerHoldingLock.promise;
            const peerChannel = new MockBroadcastChannel('riskhub-auth-refresh', hub);
            peerChannel.postMessage({
                type: 'refresh_succeeded',
                sourceTabId: 'peer-tab-a',
                completedAt: Date.now(),
                session: makeSession(7, 'peer-fresh-token'),
            });
            peerChannel.close();
        });

        await peerEntered.promise;
        const tabBRefresh = trySilentSessionRefresh();
        setExplicitLogoutSuppressed();
        clearAuthenticatedSession();

        peerHoldingLock.resolve();
        await peerTask;

        await expect(tabBRefresh).resolves.toBeNull();
        expect(refreshSpy).not.toHaveBeenCalled();
        expect(getSessionSnapshot().token).toBeNull();
    });

    it('preserves the refresh hint and reuses a peer refresh when a peer wins during a no-Web-Locks fallback race', async () => {
        const hub = new MockBroadcastHub();
        vi.stubGlobal(
            'BroadcastChannel',
            class extends MockBroadcastChannel {
                constructor(name: string) {
                    super(name, hub);
                }
            },
        );
        setNavigatorLocks(undefined);

        const refreshGate = deferred<TokenResponse>();
        const peerSession = makeSession(15, 'peer-winner-fresh-token');
        applyAuthenticatedSession(makeSession(15, 'tab-b-stale-token'));
        __setRefreshSessionHintForTests();

        const refreshSpy = vi.spyOn(authApi, 'refresh').mockImplementation(() => refreshGate.promise);
        const tabBRefresh = trySilentSessionRefresh();

        await vi.waitFor(() => {
            expect(refreshSpy).toHaveBeenCalledTimes(1);
        });

        // Peer tab won the concurrent rotation and broadcast its fresh session while Tab B's POST /refresh was in flight.
        const peerChannel = new MockBroadcastChannel('riskhub-auth-refresh', hub);
        peerChannel.postMessage({
            type: 'refresh_succeeded',
            sourceTabId: 'peer-tab-winner',
            completedAt: Date.now(),
            session: peerSession,
        });
        peerChannel.close();

        // Tab B's POST /refresh rejects with 401 as the concurrent rotation loser.
        refreshGate.reject(Object.assign(new Error('Refresh session not found'), { status: 401 }));

        await expect(tabBRefresh).resolves.toBe('peer-winner-fresh-token');
        expect(hasRefreshSessionHint()).toBe(true);
        expect(getSessionSnapshot()).toMatchObject({
            token: 'peer-winner-fresh-token',
            user: { id: 15 },
            bootstrapStatus: 'authenticated',
        });
    });
});
