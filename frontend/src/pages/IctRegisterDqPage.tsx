import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { AlertCircle, CheckCircle2, ChevronDown, ChevronRight, CircleDashed } from 'lucide-react';

import { reportOrigin } from '@/pages/shared/useRecordBack';
import { RegisterExportLink } from '@/components/ict-register/RegisterExportLink';
import { PageContainer } from '@/components/layout/PageContainer';
import { PageHeader } from '@/components/layout/PageHeader';
import { Pagination } from '@/components/tables/Pagination';
import { TableErrorState, useTableErrorContract } from '@/components/tables/tableError';
import { RefreshButton } from '@/components/ui/RefreshButton';
import { cn } from '@/lib/utils';
import { Badge, SeverityBadge } from '@/components/ui/badge';
import { Button, buttonVariants } from '@/components/ui/button';
import { useTranslation } from '@/i18n/hooks';
import type { SeverityBand } from '@/lib/severity';
import { apiClient, isForbiddenApiError } from '@/services/apiClient';
import { ictRegisterDqApi } from '@/services/ictRegisterDqApi';
import type { IctDqCheck, IctDqViolationsPage, IctRegisterDq } from '@/types/ictRegisterDq';

import {
    DQ_DETAIL_PAGE_SIZE,
    type DqStatusFilter,
    dqAreaKey,
    dqSeverityKey,
    filterChecks,
    isFinding,
    isProductionInert,
    localizeRegisterRowLabel,
    parseDqPageQueryParams,
    summarizeChecks,
    violatingRowPath,
} from './ictRegisterDq/dqPresentation';
import { ReadAccessDeniedState } from './shared/ReadAccessDeniedState';
import { EmptyState, LoadingState } from '@/components/ui/state';
import { Card } from '@/components/ui/card';

function StatusPill({ check }: { check: IctDqCheck }) {
    const { t } = useTranslation('ictRegisterDq');
    const testId = `dq-status-${check.check_id}`;
    if (isFinding(check)) {
        return (
            <Badge data-testid={testId} tone="danger" icon={AlertCircle}>
                {t('status.finding')}
            </Badge>
        );
    }
    if (isProductionInert(check)) {
        // A quiet check with no app column feeding it (DQ-23): muted "not
        // yet measurable", never a false OK.
        return (
            <Badge data-testid={testId} tone="neutral" icon={CircleDashed} title={t('status.not_measurable_hint')}>
                {t('status.not_measurable')}
            </Badge>
        );
    }
    return (
        <Badge data-testid={testId} tone="success" icon={CheckCircle2}>
            {t('status.ok')}
        </Badge>
    );
}

/** DQ severities on the D1 scale (medium → warning, high → severity-high, critical → danger). */
const DQ_SEVERITY_BAND: Readonly<Record<string, SeverityBand>> = {
    medium: 'medium',
    high: 'high',
    critical: 'critical',
};

function SeverityChip({ severity }: { severity: string }) {
    const { t } = useTranslation('ictRegisterDq');
    const key = dqSeverityKey(severity);
    const band = key ? DQ_SEVERITY_BAND[key] : undefined;
    if (!key || !band) {
        return <Badge tone="neutral">{severity}</Badge>;
    }
    return <SeverityBadge band={band} label={t(`severity.${key}`)} />;
}

interface DqDetailState {
    page: IctDqViolationsPage | null;
    isLoading: boolean;
    hasError: boolean;
}

function ViolatingRows({
    check,
    detail,
    onRetry,
    onPage,
}: {
    check: IctDqCheck;
    detail: DqDetailState | undefined;
    onRetry: () => void;
    onPage: (offset: number) => void;
}) {
    const { t } = useTranslation('ictRegisterDq');
    const [search] = useSearchParams();
    const origin = reportOrigin('quality', search);
    const page = detail?.page;
    // The catalog contains a preview, not necessarily the requested page. Do
    // not expose a link that disappears when the detail request starts.
    const pending = !detail || detail.isLoading;
    const rows = page?.items ?? [];
    const showRows = !pending && !detail?.hasError;
    return (
        <div className="mt-3 border-t border-tint/10 pt-3 space-y-1.5">
            {pending ? (
                <p role="status" className="text-muted-foreground text-sm">
                    {t('rows_loading')}
                </p>
            ) : null}
            {detail?.hasError ? (
                <div role="alert" className="flex items-center gap-3 text-sm text-destructive">
                    <span>{t('rows_error')}</span>
                    <Button variant="outline" size="compact" onClick={onRetry}>
                        {t('actions.retry_rows')}
                    </Button>
                </div>
            ) : null}
            {showRows && rows.length === 0 ? (
                <p className="text-muted-foreground text-sm">{t('rows_empty')}</p>
            ) : null}
            {showRows
                ? rows.map((row, index) => {
                      const path = violatingRowPath(row);
                      const label = (
                          <>
                              <span className="text-muted-foreground text-xs uppercase tracking-wide mr-2">
                                  {t(`entities.${row.entity_type}`, {
                                      defaultValue: row.entity_type,
                                  })}
                              </span>
                              {localizeRegisterRowLabel(row.label, t)}
                          </>
                      );
                      return (
                          <div
                              key={`${row.entity_type}-${row.entity_id}-${index}`}
                              data-register-row={`${check.check_id}-${row.entity_type}-${row.entity_id}`}
                              className="text-sm"
                          >
                              {path ? (
                                  <Link
                                      to={path}
                                      data-row-detail=""
                                      state={origin}
                                      className="text-foreground hover:text-accent-text transition-colors underline decoration-border hover:decoration-accent"
                                  >
                                      {label}
                                  </Link>
                              ) : (
                                  <span className="text-foreground">{label}</span>
                              )}
                          </div>
                      );
                  })
                : null}
            {page && page.total > page.limit ? (
                <Pagination
                    mode="cursor"
                    className="pt-3"
                    hasPrevious={page.offset > 0}
                    hasNext={page.offset + page.limit < page.total}
                    isLoading={detail?.isLoading}
                    onPrevious={() => onPage(Math.max(0, page.offset - page.limit))}
                    onNext={() => onPage(page.offset + page.limit)}
                    summary={t('rows_page', {
                        from: page.offset + 1,
                        to: Math.min(page.offset + page.items.length, page.total),
                        total: page.total,
                    })}
                />
            ) : null}
        </div>
    );
}

export function IctRegisterDqPage() {
    const { t } = useTranslation('ictRegisterDq');
    // Committee drill-down deep links (#51): ?check= pre-expands the
    // producing check; ?status=findings pre-applies the findings filter.
    const [searchParams, setSearchParams] = useSearchParams();
    const queryState = parseDqPageQueryParams(searchParams);
    const [data, setData] = useState<IctRegisterDq | null>(null);
    const [isLoading, setIsLoading] = useState(true);
    const [errorKey, setErrorKey] = useState<string | null>(null);
    const [isAccessDenied, setIsAccessDenied] = useState(false);
    const [details, setDetails] = useState<Record<string, DqDetailState>>({});
    const activeDetail = useRef<{ checkId: string; offset: number } | null>(null);
    const detailGeneration = useRef(0);
    const expandedCheckId = queryState.expandedCheckId;
    const detailOffset = queryState.detailOffset;
    useLayoutEffect(() => {
        activeDetail.current = expandedCheckId ? { checkId: expandedCheckId, offset: detailOffset } : null;
    }, [detailOffset, expandedCheckId]);

    useEffect(() => {
        const rawOffset = searchParams.get('dq_offset');
        if (
            queryState.expandedCheckId &&
            rawOffset !== null &&
            rawOffset !== String(queryState.detailOffset)
        ) {
            const next = new URLSearchParams(searchParams);
            next.set('dq_offset', String(queryState.detailOffset));
            setSearchParams(next, { replace: true });
        }
    }, [
        queryState.detailOffset,
        queryState.expandedCheckId,
        searchParams,
        setSearchParams,
    ]);

    const fetchDq = useCallback(async () => {
        setIsLoading(true);
        setErrorKey(null);
        try {
            setData(await ictRegisterDqApi.getDataQuality());
            setIsAccessDenied(false);
        } catch (error) {
            if (isForbiddenApiError(error)) {
                setIsAccessDenied(true);
            } else {
                setErrorKey(apiClient.toUiMessageKey(error));
            }
        } finally {
            setIsLoading(false);
        }
    }, []);

    useEffect(() => {
        void fetchDq();
    }, [fetchDq]);

    const fetchViolations = useCallback(async (checkId: string, offset: number) => {
        const generation = ++detailGeneration.current;
        const isActiveRequest = () => {
            const active = activeDetail.current;
            return (
                generation === detailGeneration.current &&
                active?.checkId === checkId &&
                active.offset === offset
            );
        };
        setDetails((current) => ({
            ...current,
            [checkId]: {
                page: current[checkId]?.page ?? null,
                isLoading: true,
                hasError: false,
            },
        }));
        try {
            const page = await ictRegisterDqApi.getViolations(checkId, {
                offset,
                limit: DQ_DETAIL_PAGE_SIZE,
            });
            if (!isActiveRequest()) {
                return;
            }
            const lastOffset =
                page.total === 0
                    ? 0
                    : Math.floor((page.total - 1) / DQ_DETAIL_PAGE_SIZE) *
                      DQ_DETAIL_PAGE_SIZE;
            if (offset > lastOffset) {
                setSearchParams((current) => {
                    const next = new URLSearchParams(current);
                    next.set('dq_offset', String(lastOffset));
                    return next;
                }, { replace: true });
                return;
            }
            setDetails((current) => ({
                ...current,
                [checkId]: { page, isLoading: false, hasError: false },
            }));
        } catch {
            if (!isActiveRequest()) {
                return;
            }
            setDetails((current) => ({
                ...current,
                [checkId]: {
                    page: current[checkId]?.page ?? null,
                    isLoading: false,
                    hasError: true,
                },
            }));
        }
    }, [setSearchParams]);

    useEffect(() => {
        const checkId = queryState.expandedCheckId;
        if (!data || !checkId) return;
        const check = filterChecks(data.checks, queryState.statusFilter).find((entry) => entry.check_id === checkId);
        const visibleCount = check?.visible_count ?? check?.violating_rows.length ?? 0;
        if (visibleCount > 0) {
            void fetchViolations(checkId, queryState.detailOffset);
        }
    }, [data, fetchViolations, queryState.detailOffset, queryState.expandedCheckId, queryState.statusFilter]);

    const updateExpandedCheck = (checkId: string | null, offset = 0) => {
        const next = new URLSearchParams(searchParams);
        if (checkId) {
            next.set('check', checkId);
            next.set('dq_offset', String(offset));
        } else {
            next.delete('check');
            next.delete('dq_offset');
        }
        setSearchParams(next);
    };

    // FR-P3-4 (N17 / C3 / C4): the DQ screen does not consume SortableTable, so it
    // drives the shared table-error contract directly. `hasData` decides whether a
    // failed fetch replaces the screen (first load) or overlays a retry banner above
    // the last-good summary — a dropped request is never a false 0/0/0.
    const hasData = data !== null;
    const errorContract = useTableErrorContract({ isError: errorKey !== null, hasData });

    // D7: the page title is the route's one `h1` (and `document.title`) in every state.
    const pageHeader = <PageHeader title={t('title')} description={t('subtitle')} />;

    if (isAccessDenied) {
        return (
            <PageContainer>
                {pageHeader}
                <ReadAccessDeniedState />
            </PageContainer>
        );
    }

    // Explicit aria-busy loading branch — only while there is nothing to show yet.
    // A refetch over existing data keeps the (stale) summary and spins the refresh
    // button instead of flashing 0/0/0 during load (C3).
    if (isLoading && !hasData) {
        return (
            <PageContainer>
                {pageHeader}
                <div data-loading="true">
                    <LoadingState label={t('loading')} testId="dq-loading" className="py-24" />
                </div>
            </PageContainer>
        );
    }

    // Failed first load with no last-good data → replace the screen with the shared
    // localized error + retry, never an empty/zero state (C4, N17).
    if (errorContract.showErrorBlock) {
        return (
            <PageContainer>
                {pageHeader}
                <TableErrorState
                    onRetry={() => void fetchDq()}
                    isRetrying={isLoading}
                    testId="dq-error"
                />
            </PageContainer>
        );
    }

    const checks = data?.checks ?? [];
    const summary = summarizeChecks(checks);
    const visibleChecks = filterChecks(checks, queryState.statusFilter);
    const selectStatus = (status: DqStatusFilter) => {
        if (status === queryState.statusFilter) return;
        const next = new URLSearchParams(searchParams);
        if (status === 'all') next.delete('status');
        else next.set('status', status);
        if (!filterChecks(checks, status).some((check) => check.check_id === expandedCheckId)) {
            next.delete('check');
            next.delete('dq_offset');
        }
        setSearchParams(next);
    };
    const totals = [
        { status: 'all', id: 'total', label: t('summary.checks'), value: summary.total, color: 'text-foreground' },
        { status: 'findings', id: 'findings', label: t('summary.findings'), value: summary.findings,
            color: summary.findings > 0 ? 'text-destructive' : 'text-foreground' },
        { status: 'ok', id: 'ok', label: t('summary.ok'), value: summary.ok,
            color: summary.ok > 0 ? 'text-success-text' : 'text-foreground' },
        { status: 'not_measurable', id: 'not-measurable', label: t('status.not_measurable'),
            value: summary.notMeasurable, color: 'text-muted-foreground' },
    ] as const;

    return (
        <PageContainer>
            <PageHeader
                title={t('title')}
                description={t('subtitle')}
                actions={(
                    <>
                        {/* FR-P5-8 (S2 / N21): discoverability link to the register export,
                            gated on the separate can_download_dora_register capability. */}
                        <RegisterExportLink className={buttonVariants({ variant: 'accent' })} />
                        <RefreshButton
                            label={t('actions.refresh')}
                            onRefresh={() => void fetchDq()}
                            isFetching={isLoading}
                            data-testid="dq-refresh-button"
                        />
                    </>
                )}
            />

            <div className="space-y-3">
                <div role="group" aria-label={t('filters.status')} className="grid grid-cols-2 gap-3 md:grid-cols-4">
                    {totals.map(({ status, id, label, value, color }) => (
                        <Card
                            key={status}
                            as="button"
                            interactive
                            padding="compact"
                            aria-pressed={queryState.statusFilter === status}
                            onClick={() => selectStatus(status)}
                            className={cn(
                                'flex flex-col justify-between gap-1 text-left',
                                queryState.statusFilter === status && 'ring-2 ring-accent',
                            )}
                        >
                            <span className="text-sm font-medium text-muted-foreground">{label}</span>{' '}
                            <span data-testid={`dq-summary-${id}`} className={cn('text-3xl font-bold tabular-nums', color)}>
                                {value}
                            </span>
                        </Card>
                    ))}
                </div>
                <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 text-sm text-muted-foreground">
                    <p>{t('filters.label')}</p>
                    <p className="font-medium" data-testid="dq-violations">
                        {t('summary.violations', { total: summary.violatingRowCount })}
                    </p>
                </div>
            </div>

            {/* S10 (FR-P5-5): a positive all-clear when the register has checks but
                zero findings — never a bare "0" that reads like missing data. */}
            {summary.ok > 0 && summary.findings === 0 && !errorKey ? (
                <div
                    data-testid="dq-all-clear"
                    className="flex items-center gap-3 rounded-2xl border border-success/20 bg-success/5 p-6 shadow-glass backdrop-blur-xl"
                >
                    <CheckCircle2 className="h-6 w-6 text-success-text shrink-0" aria-hidden="true" />
                    <div>
                        <p className="text-success-text font-bold">{t('all_clear.title')}</p>
                        <p className="text-muted-foreground text-sm">
                            {summary.notMeasurable > 0
                                ? t('all_clear.body_with_unmeasurable', {
                                      passed: summary.ok,
                                      notMeasurable: summary.notMeasurable,
                                  })
                                : t('all_clear.body', { count: summary.total })}
                        </p>
                    </div>
                </div>
            ) : null}

            {/* Refetch failed while last-good data is shown → non-blocking banner over
                the stale summary (error-overlay), never a silent revert to empty. */}
            {errorContract.showErrorBanner && (
                <TableErrorState
                    variant="banner"
                    onRetry={() => void fetchDq()}
                    isRetrying={isLoading}
                    testId="dq-error-banner"
                />
            )}

            <div className="space-y-3" data-testid="dq-check-list">
                {visibleChecks.map((check) => {
                    const visibleCount = check.visible_count ?? check.violating_rows.length;
                    const isExpandable = visibleCount > 0;
                    const isExpanded = queryState.expandedCheckId === check.check_id;
                    const checkTitle = t(`checks.${check.check_id}`, { defaultValue: check.title_cs });
                    const showScopedRowsNote =
                        visibleCount < check.count && (visibleCount === 0 || isExpanded);
                    return (
                        <Card key={check.check_id}>
                            <Button
                                variant="ghost"
                                data-testid={`dq-check-${check.check_id}`}
                                aria-expanded={isExpandable ? isExpanded : undefined}
                                aria-controls={
                                    isExpandable ? `dq-panel-${check.check_id}` : undefined
                                }
                                disabled={!isExpandable}
                                onClick={() =>
                                    updateExpandedCheck(isExpanded ? null : check.check_id)
                                }
                                className="h-auto w-full flex-col items-stretch justify-start gap-3 whitespace-normal p-0 text-left font-normal hover:bg-transparent disabled:cursor-default disabled:opacity-100 md:flex-row md:items-center"
                            >
                                <div className="flex items-center gap-3 flex-1 min-w-0">
                                    {isExpandable ? (
                                        isExpanded ? (
                                            <ChevronDown aria-hidden="true" className="h-4 w-4 text-muted-foreground shrink-0" />
                                        ) : (
                                            <ChevronRight aria-hidden="true" className="h-4 w-4 text-muted-foreground shrink-0" />
                                        )
                                    ) : (
                                        <span className="w-4 shrink-0" />
                                    )}
                                    <span className="font-mono text-xs text-muted-foreground shrink-0">
                                        {check.check_id}
                                    </span>
                                    <span className="min-w-0 break-words font-semibold text-foreground" title={checkTitle}>
                                        {checkTitle}
                                    </span>
                                </div>
                                <div className="flex items-center gap-3 shrink-0">
                                    <span className="text-xs text-muted-foreground font-medium">
                                        {t(`areas.${dqAreaKey(check.area) ?? 'links'}`)}
                                    </span>
                                    <SeverityChip severity={check.severity} />
                                    <span
                                        data-testid={`dq-count-${check.check_id}`}
                                        className="text-sm font-bold text-foreground tabular-nums"
                                    >
                                        {check.count}
                                    </span>
                                    <StatusPill check={check} />
                                </div>
                            </Button>
                            {/* S12 (FR-P5-5): the count badge is global, while
                                visible_count is RBAC-scoped. Keep that distinction
                                visible even when zero visible rows make the details
                                intentionally non-expandable. */}
                            {showScopedRowsNote ? (
                                <p
                                    data-testid={`dq-rows-scoped-${check.check_id}`}
                                    className="mt-3 text-muted-foreground text-xs italic"
                                >
                                    {t('rows_scoped', {
                                        shown: visibleCount,
                                        count: check.count,
                                    })}
                                </p>
                            ) : null}
                            {isExpandable ? (
                                <div
                                    id={`dq-panel-${check.check_id}`}
                                    data-testid={`dq-rows-${check.check_id}`}
                                    hidden={!isExpanded}
                                >
                                    {isExpanded ? (
                                        <ViolatingRows
                                            check={check}
                                            detail={details[check.check_id]}
                                            onRetry={() =>
                                                void fetchViolations(
                                                    check.check_id,
                                                    queryState.detailOffset
                                                )
                                            }
                                            onPage={(offset) =>
                                                updateExpandedCheck(check.check_id, offset)
                                            }
                                        />
                                    ) : null}
                                </div>
                            ) : null}
                        </Card>
                    );
                })}
                {!isLoading && visibleChecks.length === 0 && (
                    <Card padding="none">
                        <EmptyState
                            title={t('empty')}
                            kind={queryState.statusFilter === 'all' ? 'no-data' : 'no-results'}
                            action={queryState.statusFilter !== 'all' && (
                                <Button variant="secondary" onClick={() => selectStatus('all')}>{t('filters.all')}</Button>
                            )}
                        />
                    </Card>
                )}
            </div>
        </PageContainer>
    );
}

export default IctRegisterDqPage;
