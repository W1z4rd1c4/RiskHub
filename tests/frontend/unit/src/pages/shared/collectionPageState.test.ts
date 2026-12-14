import { act, renderHook } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import {
    applyCollectionStatePatch,
    createCollectionFailurePatch,
    createCollectionInitialState,
    createCollectionSuccessPatch,
    resolveCollectionOutcome,
    resolveCollectionLoadFailure,
    useCollectionDataState,
} from '@/pages/shared/collectionPageState';
import { ApiClientError } from '@/services/apiClient';

describe('resolveCollectionLoadFailure', () => {
    it('classifies 403 failures as denied and clears stale collection state', () => {
        const result = resolveCollectionLoadFailure(
            new ApiClientError({ status: 403, messageKey: 'errors.forbidden' })
        );

        expect(result).toEqual({
            errorKey: null,
            isAccessDenied: true,
            shouldClearCollection: true,
            shouldMarkUnloaded: true,
        });
    });

    it.each([404, 500])('preserves %i collection state unless the caller opts into clearing', (status) => {
        const result = resolveCollectionLoadFailure(
            new ApiClientError({ status, messageKey: 'errors.server' }),
            { fallbackErrorKey: 'errors.load_failed' }
        );

        expect(result).toEqual({
            errorKey: 'errors.load_failed',
            isAccessDenied: false,
            shouldClearCollection: false,
            shouldMarkUnloaded: false,
        });
    });

    it('allows callers to keep their existing non-403 clear-and-message behavior', () => {
        const error = new ApiClientError({ status: 500, messageKey: 'errors.server' });
        const result = resolveCollectionLoadFailure(error, {
            clearOnNonForbidden: true,
            toErrorKey: (loadError) => (loadError === error ? 'errors.server' : 'errors.load_failed'),
        });

        expect(result).toEqual({
            errorKey: 'errors.server',
            isAccessDenied: false,
            shouldClearCollection: true,
            shouldMarkUnloaded: false,
        });
    });
});

describe('collection state patches', () => {
    it('creates a success patch with rows, groups, capabilities, and loaded state', () => {
        const patch = createCollectionSuccessPatch({
            items: [{ id: 1 }],
            groups: [{ value: 'group', label: 'Group', count: 1, active_count: 1, highlighted_count: 0 }],
            capabilities: { can_export: true },
            total: 7,
        });

        expect(patch).toEqual({
            items: [{ id: 1 }],
            groups: [{ value: 'group', label: 'Group', count: 1, active_count: 1, highlighted_count: 0 }],
            capabilities: { can_export: true },
            totalCount: 7,
            errorKey: null,
            isAccessDenied: false,
            hasLoadedOnce: true,
        });
    });

    it('creates a forbidden failure patch that clears stale collection data', () => {
        const patch = createCollectionFailurePatch(
            new ApiClientError({ status: 403, messageKey: 'errors.forbidden' }),
            { fallbackErrorKey: 'errors.load_failed' }
        );

        expect(patch).toEqual({
            items: [],
            groups: [],
            capabilities: null,
            totalCount: 0,
            errorKey: null,
            isAccessDenied: true,
            hasLoadedOnce: false,
        });
    });

    it('creates a non-forbidden failure patch without clearing by default', () => {
        const patch = createCollectionFailurePatch(
            new ApiClientError({ status: 500, messageKey: 'errors.server' }),
            { fallbackErrorKey: 'errors.load_failed' }
        );

        expect(patch).toEqual({
            errorKey: 'errors.load_failed',
            isAccessDenied: false,
        });
    });
});

describe('resolveCollectionOutcome', () => {
    it('distinguishes initial loading, successful empty data, and a later stale failure', () => {
        const initialState = createCollectionInitialState<{ id: number }>();

        expect(resolveCollectionOutcome(initialState, true)).toEqual({
            kind: 'initial-loading',
        });

        const successfulEmptyState = applyCollectionStatePatch(
            initialState,
            createCollectionSuccessPatch({
                items: [],
                groups: [],
                capabilities: null,
                total: 0,
            }),
        );
        expect(resolveCollectionOutcome(successfulEmptyState, false)).toEqual({
            kind: 'empty',
            isRefreshing: false,
        });

        const staleEmptyState = applyCollectionStatePatch(
            successfulEmptyState,
            createCollectionFailurePatch(
                new ApiClientError({ status: 500, messageKey: 'errors.server' }),
                { fallbackErrorKey: 'errors.load_failed' },
            ),
        );
        expect(resolveCollectionOutcome(staleEmptyState, false)).toEqual({
            kind: 'stale-with-error',
            errorKey: 'errors.load_failed',
            isRetrying: false,
        });
    });
});

describe('collection state model', () => {
    it('keeps forQuery pure until rendered query ownership is explicitly committed', () => {
        const { result } = renderHook(() => useCollectionDataState<{ id: number }>());
        act(() => {
            result.current.beginQuery('query-a');
            result.current.applySuccess('query-a', {
                items: [{ id: 1 }],
                groups: [],
                capabilities: null,
                total: 1,
            });
            result.current.commitQueryIdentity('query-a');
        });
        expect(result.current.isQueryCurrent('query-a')).toBe(true);

        const maskedQueryB = result.current.forQuery('query-b');

        expect(maskedQueryB.items).toEqual([]);
        expect(result.current.isQueryCurrent('query-a')).toBe(true);
        expect(result.current.isQueryCurrent('query-b')).toBe(false);
        act(() => result.current.commitQueryIdentity('query-b'));
        expect(result.current.isQueryCurrent('query-a')).toBe(false);
        expect(result.current.isQueryCurrent('query-b')).toBe(true);
    });

    it('keeps forQuery stable across renders until the collection state changes', () => {
        const { result, rerender } = renderHook(() => useCollectionDataState<{ id: number }>());
        act(() => {
            result.current.beginQuery('query-a');
            result.current.applySuccess('query-a', {
                items: [{ id: 1 }],
                groups: [],
                capabilities: null,
                total: 1,
            });
        });
        const loadedForQuery = result.current.forQuery;

        rerender();

        expect(result.current.forQuery).toBe(loadedForQuery);
        expect(result.current.forQuery('query-a').items).toEqual([{ id: 1 }]);
        act(() => {
            result.current.beginQuery('query-b');
        });
        expect(result.current.forQuery).not.toBe(loadedForQuery);
        expect(result.current.forQuery('query-a').isCurrentQuery).toBe(false);
        expect(result.current.forQuery('query-b')).toMatchObject({ isCurrentQuery: true, items: [] });
    });

    it('applies a success patch while preserving capabilities and loaded state in one place', () => {
        const state = createCollectionInitialState<{ id: number }>();
        const nextState = applyCollectionStatePatch(state, createCollectionSuccessPatch({
            items: [{ id: 7 }],
            groups: [{ value: 'open', label: 'Open', count: 1, active_count: 1, highlighted_count: 0 }],
            capabilities: { can_export: true },
            total: 1,
        }));

        expect(nextState).toEqual({
            items: [{ id: 7 }],
            groups: [{ value: 'open', label: 'Open', count: 1, active_count: 1, highlighted_count: 0 }],
            capabilities: { can_export: true },
            totalCount: 1,
            errorKey: null,
            isAccessDenied: false,
            hasLoadedOnce: true,
        });
    });

    it('clears stale rows on forbidden failures without scattering the rule across pages', () => {
        const state = {
            ...createCollectionInitialState<{ id: number }>(),
            items: [{ id: 1 }],
            groups: [{ value: 'old', label: 'Old', count: 1, active_count: 1, highlighted_count: 0 }],
            capabilities: { can_export: true },
            totalCount: 1,
            hasLoadedOnce: true,
        };
        const nextState = applyCollectionStatePatch(
            state,
            createCollectionFailurePatch(
                new ApiClientError({ status: 403, messageKey: 'errors.forbidden' })
            )
        );

        expect(nextState).toEqual({
            items: [],
            groups: [],
            capabilities: null,
            totalCount: 0,
            errorKey: null,
            isAccessDenied: true,
            hasLoadedOnce: false,
        });
    });
});
