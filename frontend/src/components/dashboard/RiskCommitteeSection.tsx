import { useEffect } from 'react';
import { useQuery } from '@tanstack/react-query';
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
    const { data: summary, isPending, isError, error } = useQuery({
        queryKey: dashboardKeys.committeeSummary(),
        queryFn: ({ signal }) => dashboardApi.fetchCommitteeSummary({ signal }),
        staleTime: COMMITTEE_STALE_TIME_MS,
    });

    useEffect(() => {
        if (error) {
            logError('Failed to fetch committee summary:', error);
        }
    }, [error]);

    if (isPending) {
        return <RiskCommitteeLoadingState />;
    }

    if (isError || !summary) {
        return <RiskCommitteeErrorState message={t('errors.load_failed')} t={t} />;
    }

    return <RiskCommitteeSummaryContent summary={summary} t={t} />;
}
