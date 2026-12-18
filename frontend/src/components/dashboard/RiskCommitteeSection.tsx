import { useEffect } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ErrorState } from '@/components/ui/state';
import { shouldRetryProtectedQuery } from '@/lib/queryClient';
import { dashboardKeys } from '@/lib/queryKeys/dashboard';
import { ReadAccessDeniedState } from '@/pages/shared/ReadAccessDeniedState';
import { isForbiddenApiError, isSingleRecordUnavailableError } from '@/services/apiClient';
import { dashboardApi } from '@/services/dashboardApi';
import { useTranslation } from '@/i18n/hooks';
import { logError } from '@/services/logger';
import { QuarterlyComparisonWidget } from './QuarterlyComparisonWidget';
import {
    RiskCommitteeErrorState,
    RiskCommitteeLoadingState,
    RiskCommitteeSummaryContent,
} from './RiskCommitteeCards';

const COMMITTEE_STALE_TIME_MS = 60_000;

export function RiskCommitteeSection() {
    const { t } = useTranslation('dashboard');
    const queryClient = useQueryClient();
    const { data: summary, isPending, isError, isFetching, error, refetch } = useQuery({
        queryKey: dashboardKeys.committeeSummary(),
        queryFn: async ({ signal }) => {
            try {
                return await dashboardApi.fetchCommitteeSummary({ signal });
            } catch (queryError) {
                if (isSingleRecordUnavailableError(queryError)) {
                    queryClient.setQueryData(dashboardKeys.committeeSummary(), null);
                }
                throw queryError;
            }
        },
        staleTime: COMMITTEE_STALE_TIME_MS,
        retry: (failureCount, queryError) => shouldRetryProtectedQuery(queryClient, failureCount, queryError),
    });

    useEffect(() => {
        if (error) {
            logError('Failed to fetch committee summary:', error);
        }
    }, [error]);

    const isAccessDenied = error !== null && isForbiddenApiError(error);
    const visibleSummary = error !== null && isSingleRecordUnavailableError(error) ? null : summary;

    if (isAccessDenied) {
        return <ReadAccessDeniedState />;
    }

    return (
        <div className="space-y-6">
            {visibleSummary && isError ? (
                <ErrorState
                    variant="banner"
                    message={t('errors.load_failed')}
                    onRetry={() => void refetch()}
                    isRetrying={isFetching}
                />
            ) : null}
            <QuarterlyComparisonWidget />
            {isPending ? (
                <RiskCommitteeLoadingState />
            ) : !visibleSummary ? (
                <RiskCommitteeErrorState
                    message={isError ? t('errors.load_failed') : null}
                    onRetry={isError ? () => void refetch() : undefined}
                    isRetrying={isFetching}
                    t={t}
                />
            ) : (
                <RiskCommitteeSummaryContent
                    summary={visibleSummary}
                    t={t}
                />
            )}
        </div>
    );
}
