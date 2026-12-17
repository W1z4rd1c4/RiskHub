import { useCallback, useRef } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useLocation, useParams } from 'react-router-dom';

import { useSessionMutationOwner } from '@/hooks/useMutationOwner';
import { resolveCapabilityFlag } from '@/lib/capabilities';
import { invalidateCommitteeQueries } from '@/lib/queryClient';

import { useRestoreWithFeedback } from '../shared/useRestoreWithFeedback';
import { useDetailQuery } from './useDetailQuery';

export type ProtectedDetailMode = 'view' | 'new' | 'edit';
interface RestorableRecord {
    id: number;
    capabilities?: { can_archive: boolean; can_update: boolean; can_restore: boolean } | null;
}
interface ProtectedDetailOptions<T> {
    mode: ProtectedDetailMode;
    entity: string;
    load: (id: number, signal?: AbortSignal) => Promise<T>;
    restore: (id: number) => Promise<unknown>;
    name: (record: T) => string;
}

/** One read/cache/restore lifecycle; entity adapters supply their existing APIs. */
export function useProtectedDetailState<T extends RestorableRecord>({ mode, entity, load, restore, name }: ProtectedDetailOptions<T>) {
    const { id } = useParams<{ id: string }>();
    const location = useLocation();
    const queryClient = useQueryClient();
    const detail = useDetailQuery({ enabled: mode !== 'new', entity, rawId: id, load });
    const owner = useSessionMutationOwner(JSON.stringify([location.pathname, location.search, location.hash, detail.resourceId]));
    // Synchronous double-submit lock per owner epoch; a ref because the handler
    // mutates it. Keyed by epoch, so a handler from an older render only ever
    // touches its own epoch's lock and a new epoch starts unlocked.
    const pendingByEpochRef = useRef(new WeakMap<typeof owner.epoch, { value: boolean }>());
    const restoreWithFeedback = useRestoreWithFeedback();
    const { resource, refetch, setResource: setDetailResource } = detail;
    const setResource = useCallback((next: T | null) => {
        setDetailResource(next);
        void invalidateCommitteeQueries(queryClient);
    }, [queryClient, setDetailResource]);
    const restoreRecord = useCallback(async () => {
        let pending = pendingByEpochRef.current.get(owner.epoch);
        if (!pending) {
            pending = { value: false };
            pendingByEpochRef.current.set(owner.epoch, pending);
        }
        if (!resource || pending.value) return;
        const isCurrent = owner.capture();
        pending.value = true;
        try {
            const restored = await restoreWithFeedback({
                targetId: resource.id, restore: () => restore(resource.id), name: name(resource), refresh: refetch, isCurrent,
            });
            if (restored) {
                void invalidateCommitteeQueries(queryClient);
            }
        } finally {
            pending.value = false;
        }
    }, [name, owner, queryClient, refetch, resource, restore, restoreWithFeedback]);
    return {
        ...detail, setResource, restoreRecord,
        canArchive: resolveCapabilityFlag(resource?.capabilities, 'can_archive'),
        canEdit: resolveCapabilityFlag(resource?.capabilities, 'can_update'),
        canRestore: resolveCapabilityFlag(resource?.capabilities, 'can_restore'),
    };
}
