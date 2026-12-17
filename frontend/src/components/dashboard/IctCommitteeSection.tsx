import type { ReactElement } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';

import { RegisterExportLink } from '@/components/ict-register/RegisterExportLink';
import { TableErrorState, useTableErrorContract } from '@/components/tables/tableError';
import { RefreshButton } from '@/components/ui/RefreshButton';
import { useFormat, useTranslation } from '@/i18n/hooks';
import { shouldRetryProtectedQuery } from '@/lib/queryClient';
import { ictRegisterKeys } from '@/lib/queryKeys/ictRegister';
import {
    buildIctCommitteePresentation,
    type IctCommitteePresentationSection,
} from '@/pages/ictRegisterCommittee/buildIctCommitteePresentation';
import { ReadAccessDeniedState } from '@/pages/shared/ReadAccessDeniedState';
import { isForbiddenApiError, isSingleRecordUnavailableError } from '@/services/apiClient';
import { ictRegisterCommitteeApi } from '@/services/ictRegisterCommitteeApi';

import { IctCommitteeDashboardSection } from './ictCommittee/IctCommitteeDashboardSection';
import { IctCommitteeExecutiveSummarySection } from './ictCommittee/IctCommitteeExecutiveSummarySection';
import { IctCommitteeRoiReadinessSection } from './ictCommittee/IctCommitteeRoiReadinessSection';
import { EmptyState, LoadingState } from '@/components/ui/state';
import { cardClassName } from '@/components/ui/card';

const COMMITTEE_STALE_TIME_MS = 60_000;

function renderCommitteeSection(section: IctCommitteePresentationSection): ReactElement {
    switch (section.key) {
        case 'dashboard':
            return <IctCommitteeDashboardSection key={section.key} presentation={section.presentation} />;
        case 'executiveSummary':
            return <IctCommitteeExecutiveSummarySection key={section.key} presentation={section.presentation} />;
        case 'roiReadiness':
            return <IctCommitteeRoiReadinessSection key={section.key} presentation={section.presentation} />;
    }
}

export function IctCommitteeSection() {
    const { t } = useTranslation('ictRegisterCommittee');
    const format = useFormat();
    const queryClient = useQueryClient();
    const query = useQuery({
        queryKey: ictRegisterKeys.committee(),
        queryFn: async ({ signal }) => {
            try {
                return await ictRegisterCommitteeApi.getCommittee({ signal });
            } catch (queryError) {
                if (isSingleRecordUnavailableError(queryError)) {
                    queryClient.setQueryData(ictRegisterKeys.committee(), null);
                }
                throw queryError;
            }
        },
        staleTime: COMMITTEE_STALE_TIME_MS,
        retry: (failureCount, queryError) => shouldRetryProtectedQuery(queryClient, failureCount, queryError),
    });

    const isUnavailable = query.error !== null && isSingleRecordUnavailableError(query.error);
    const data = isUnavailable ? null : (query.data ?? null);
    const isAccessDenied = query.error !== null && isForbiddenApiError(query.error);
    const hasData = data !== null;
    const isError = query.isError && !isAccessDenied;
    const errorContract = useTableErrorContract({
        isError,
        hasData,
    });

    if (isAccessDenied) {
        return <ReadAccessDeniedState />;
    }

    if (query.isPending && !hasData) {
        return (
            <div data-loading="true">
                <LoadingState className="py-24" label={t('loading')} testId="committee-loading" />
            </div>
        );
    }

    if (errorContract.showErrorBlock) {
        return (
            <TableErrorState onRetry={() => void query.refetch()} isRetrying={query.isFetching} testId="committee-error" />
        );
    }

    const presentation = data
        ? buildIctCommitteePresentation(data, {
              language: format.locale,
              t,
          })
        : null;

    return (
        <div className="space-y-8">
            <div className="flex flex-col md:flex-row justify-between md:items-center gap-4">
                <div>
                    {/* D7 / DS-15: a section of the dashboard, so `h2`; the dashboard owns the `h1`. */}
                    <h2 className="font-heading text-2xl font-bold tracking-tight text-foreground">{t('title')}</h2>
                    <p className="text-muted-foreground font-medium mt-1">{t('subtitle')}</p>
                </div>
                <div className="flex flex-wrap items-center gap-3">
                    <RegisterExportLink />
                    <RefreshButton
                        label={t('actions.refresh')}
                        onRefresh={() => void query.refetch()}
                        isFetching={query.isFetching}
                        data-testid="committee-refresh-button"
                    />
                </div>
            </div>

            {errorContract.showErrorBanner && (
                <TableErrorState
                    variant="banner"
                    onRetry={() => void query.refetch()}
                    isRetrying={query.isFetching}
                    testId="committee-error-banner"
                />
            )}

            {presentation?.sections.map(renderCommitteeSection)}

            {!query.isFetching && !data && !isError && (
                <EmptyState layout="section" title={t('empty')} className={cardClassName()} testId="committee-empty" />
            )}
        </div>
    );
}
