import { useEffect, useRef, useState } from 'react';
import { useQuery, type QueryFunction, type QueryKey, type UseQueryOptions } from '@tanstack/react-query';

interface UseAdaptivePollingQueryOptions<TQueryFnData, TError = Error, TData = TQueryFnData>
    extends Omit<
        UseQueryOptions<TQueryFnData, TError, TData, QueryKey>,
        'queryKey' | 'queryFn' | 'enabled' | 'refetchInterval' | 'refetchIntervalInBackground' | 'refetchOnWindowFocus'
    > {
    queryKey: QueryKey;
    queryFn: QueryFunction<TQueryFnData, QueryKey>;
    pollMs: number;
    enabled?: boolean;
    maxBackoffMs?: number;
}

function getVisibilityState(): boolean {
    if (typeof document === 'undefined') {
        return true;
    }
    return document.visibilityState === 'visible';
}

export function useAdaptivePollingQuery<TQueryFnData, TError = Error, TData = TQueryFnData>({
    queryKey,
    queryFn,
    pollMs,
    enabled = true,
    maxBackoffMs = 300_000,
    ...options
}: UseAdaptivePollingQueryOptions<TQueryFnData, TError, TData>) {
    const [isVisible, setIsVisible] = useState(getVisibilityState);
    const [failureCount, setFailureCount] = useState(0);
    const effectivePollMs = Math.min(pollMs * 2 ** failureCount, maxBackoffMs);

    const query = useQuery({
        ...options,
        queryKey,
        queryFn,
        enabled,
        refetchInterval: enabled && isVisible ? effectivePollMs : false,
        refetchIntervalInBackground: false,
        refetchOnWindowFocus: false,
    });
    const { dataUpdatedAt, errorUpdatedAt, isFetching, refetch } = query;
    const freshnessRef = useRef({
        dataUpdatedAt,
        errorUpdatedAt,
        isFetching,
        effectivePollMs,
    });

    useEffect(() => {
        freshnessRef.current = {
            dataUpdatedAt,
            errorUpdatedAt,
            isFetching,
            effectivePollMs,
        };
    }, [dataUpdatedAt, effectivePollMs, errorUpdatedAt, isFetching]);

    useEffect(() => {
        setFailureCount(query.failureCount);
    }, [query.failureCount]);

    useEffect(() => {
        if (typeof document === 'undefined') {
            return undefined;
        }

        const handleVisibilityChange = () => {
            const nowVisible = document.visibilityState === 'visible';
            setIsVisible(nowVisible);
            if (nowVisible && enabled) {
                const {
                    dataUpdatedAt: lastDataAt,
                    errorUpdatedAt: lastErrorAt,
                    isFetching: currentlyFetching,
                    effectivePollMs: currentIntervalMs,
                } = freshnessRef.current;
                const lastSettledAt = Math.max(lastDataAt, lastErrorAt);
                const isStaleForPolling = lastSettledAt === 0 || Date.now() - lastSettledAt >= currentIntervalMs;
                if (!currentlyFetching && isStaleForPolling) {
                    void refetch();
                }
            }
        };

        document.addEventListener('visibilitychange', handleVisibilityChange);
        return () => {
            document.removeEventListener('visibilitychange', handleVisibilityChange);
        };
    }, [enabled, refetch]);

    const refresh = async () => {
        return refetch();
    };

    return {
        ...query,
        refresh,
        isPollingActive: enabled && isVisible,
        currentPollMs: enabled && isVisible ? effectivePollMs : null,
    };
}
