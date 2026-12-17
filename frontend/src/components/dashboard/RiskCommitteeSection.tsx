import { useEffect } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ErrorState } from '@/components/ui/state';
import { shouldRetryProtectedQuery } from '@/lib/queryClient';
import { dashboardKeys } from '@/lib/queryKeys/dashboard';
import { dashboardApi } from '@/services/dashboardApi';
import { useTranslation } from '@/i18n/hooks';
import { logError } from '@/services/logger';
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
        queryFn: ({ signal }) => dashboardApi.fetchCommitteeSummary({ signal }),
        staleTime: COMMITTEE_STALE_TIME_MS,
        retry: (failureCount, queryError) => shouldRetryProtectedQuery(queryClient, failureCount, queryError),
    });

    useEffect(() => {
        if (error) {
            logError('Failed to fetch committee summary:', error);
        }
    }, [error]);

    if (isPending) {
        return <RiskCommitteeLoadingState />;
    }

    if (!summary) {
        return <RiskCommitteeErrorState message={isError ? t('errors.load_failed') : null} t={t} />;
    }

    return (
        <RiskCommitteeSummaryContent
            summary={summary}
            t={t}
            banner={isError ? (
                <ErrorState
                    variant="banner"
                    message={t('errors.load_failed')}
                    onRetry={() => void refetch()}
                    isRetrying={isFetching}
                />
            ) : undefined}
        />
    );
}
