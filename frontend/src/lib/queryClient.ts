import { QueryClient, type QueryClientConfig } from '@tanstack/react-query';

import { dashboardKeys } from '@/lib/queryKeys/dashboard';
import { ictRegisterKeys } from '@/lib/queryKeys/ictRegister';
import { isSingleRecordUnavailableError } from '@/services/apiClient';

export const APP_QUERY_CLIENT_DEFAULTS: QueryClientConfig = {
    defaultOptions: {
        queries: {
            staleTime: 1000 * 60,
            retry: 1,
        },
    },
};

export function createAppQueryClient(): QueryClient {
    return new QueryClient(APP_QUERY_CLIENT_DEFAULTS);
}

/** Fail immediately on HTTP 403/404 while honoring the client's retry budget for transient errors. */
export function shouldRetryProtectedQuery(
    queryClient: QueryClient,
    failureCount: number,
    error: Error,
): boolean {
    if (isSingleRecordUnavailableError(error)) {
        return false;
    }
    const defaultRetry = queryClient.getDefaultOptions().queries?.retry;
    if (defaultRetry === false) {
        return false;
    }
    if (typeof defaultRetry === 'number') {
        return failureCount < defaultRetry;
    }
    if (typeof defaultRetry === 'function') {
        return defaultRetry(failureCount, error);
    }
    return failureCount < 1;
}

export function invalidateCommitteeQueries(queryClient: QueryClient): Promise<void[]> {
    return Promise.all([
        queryClient.invalidateQueries({ queryKey: dashboardKeys.committeeSummary() }),
        queryClient.invalidateQueries({ queryKey: ictRegisterKeys.committee() }),
    ]);
}
