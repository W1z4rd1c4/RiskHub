import { useState, useEffect, useCallback, useMemo } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { useAuthz } from '@/authz/useAuthz';
import { translateUiMessage, useFormat, useTranslation } from '@/i18n/hooks';
import {
    ClipboardCheck,
    Filter,
    User,
    History,
    Sheet,
    Shield,
    Target,
} from 'lucide-react';
import { executionApi } from '@/services/executionApi';
import { reportApi } from '@/services/reportApi';
import type { ExecutionAuditItem, ExecutionListCapabilities, ExecutionResult } from '@/types/execution';
import { reportOrigin } from '@/pages/shared/useRecordBack';
import { parseRegisterPage } from '@/pages/shared/registerListQuery';
import { Pagination } from '@/components/tables';
import { PageContainer } from '@/components/layout/PageContainer';
import { PageHeader } from '@/components/layout/PageHeader';
import { Badge } from '@/components/ui/badge';
import { Button, buttonVariants } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Field } from '@/components/ui/field';
import { RefreshButton } from '@/components/ui/RefreshButton';
import { AccessDeniedState, EmptyState, ErrorState, LoadingState, Skeleton } from '@/components/ui/state';
import { PINNED_NAME_CLASS, STICKY_HEADER_CLASS, Table, TBody, TD, TH, THead, TR } from '@/components/ui/table';
import { ThemedSelect } from '@/components/ui/ThemedSelect';
import { resolveCapabilityFlag } from '@/lib/capabilities';
import { getExecutionResultMeta } from '@/lib/executionResult';
import { logError } from '@/services/logger';
import {
    resolveCollectionOutcome,
    useCollectionDataState,
    useLatestRequestGuard,
} from '@/pages/shared/collectionPageState';

const AUDIT_TRAIL_SKELETON_ROWS = 5;

export function AuditTrailPage() {
    const { t } = useTranslation(['controls', 'common']);
    const format = useFormat();
    const authz = useAuthz();
    const navigate = useNavigate();

    const {
        applyFailure,
        applySuccess,
        beginQuery,
        forQuery,
        isLoading: collectionIsLoading,
        setIsLoading,
    } = useCollectionDataState<ExecutionAuditItem, ExecutionListCapabilities>();
    const { beginRequest, isCurrentRequest } = useLatestRequestGuard();
    const location = useLocation();
    const { currentPage, resultFilter, reportState } = useMemo(() => {
        const search = new URLSearchParams(location.search);
        const result = search.get('result');
        const resultFilter: ExecutionResult | '' =
            result === 'passed' || result === 'failed' || result === 'warning' || result === 'not_applicable'
                ? result : '';
        return {
            currentPage: parseRegisterPage(search.get('page')),
            resultFilter,
            reportState: reportOrigin('history', search),
        };
    }, [location.search]);
    const setView = (value: string, nextPage = 1) => {
        const next = new URLSearchParams(location.search);
        if (value) next.set('result', value);
        else next.delete('result');
        if (nextPage > 1) next.set('page', String(nextPage));
        else next.delete('page');
        void navigate({ pathname: location.pathname, search: next.toString(), hash: location.hash });
    };
    const [isCsvExporting, setIsCsvExporting] = useState(false);
    const [csvError, setCsvError] = useState<{ result?: ExecutionResult } | null>(null);
    const limit = 50;
    const queryKey = `${currentPage}:${resultFilter}`;
    const queryState = forQuery(queryKey);
    const {
        capabilities,
        items: executions,
        totalCount,
    } = queryState;
    const isLoading = collectionIsLoading || !queryState.isCurrentQuery;
    const outcome = resolveCollectionOutcome(queryState, isLoading);

    const fetchExecutions = useCallback(async () => {
        const requestQuery = queryKey;
        const requestId = beginRequest();
        setIsLoading(true);
        try {
            const skip = (currentPage - 1) * limit;
            const data = await executionApi.getExecutions({
                skip,
                limit,
                result: resultFilter || undefined
            });
            if (!isCurrentRequest(requestId)) return;
            applySuccess(requestQuery, {
                items: data.items,
                groups: [],
                capabilities: data.capabilities ?? null,
                total: data.total,
            });
        } catch (err) {
            if (!isCurrentRequest(requestId)) return;
            applyFailure(err, { fallbackErrorKey: 'common:tables.error.message' });
            logError('Failed to fetch audit trail:', err);
        } finally {
            if (isCurrentRequest(requestId)) {
                setIsLoading(false);
            }
        }
    }, [
        applyFailure,
        applySuccess,
        beginRequest,
        currentPage,
        isCurrentRequest,
        queryKey,
        resultFilter,
        setIsLoading,
    ]);

    const downloadCsv = useCallback(async (result?: ExecutionResult) => {
        setIsCsvExporting(true);
        setCsvError(null);
        try {
            await reportApi.downloadAuditTrailCsv({ result });
        } catch (error) {
            logError('Failed to download audit trail CSV.', error);
            setCsvError({ result });
        } finally {
            setIsCsvExporting(false);
        }
    }, []);

    useEffect(() => {
        beginQuery(queryKey);
        void fetchExecutions();
    }, [beginQuery, fetchExecutions, queryKey]);

    // D7: the page title is the route's `h1` and `document.title` in every state.
    if (outcome.kind === 'denied') {
        return (
            <PageContainer>
                <PageHeader title={t('audit_trail.title')} />
                <AccessDeniedState descriptionKey="access.denied_control_execution_history" />
            </PageContainer>
        );
    }

    if (outcome.kind === 'fatal-error') {
        return (
            <PageContainer>
                <PageHeader title={t('audit_trail.title')} description={t('audit_trail.subtitle')} />
                <ErrorState
                    message={translateUiMessage(t, outcome.errorKey)}
                    onRetry={() => void fetchExecutions()}
                    retryLabel={t('common:actions.retry')}
                    isRetrying={outcome.isRetrying}
                />
            </PageContainer>
        );
    }

    return (
        <PageContainer>
            <PageHeader
                title={t('audit_trail.title')}
                description={t('audit_trail.subtitle')}
                actions={(
                    <>
                        {authz.canViewActivityLog ? (
                            <Link to="/activity-log" className={buttonVariants({ variant: 'outline' })}>
                                {t('admin:activity_log.title')}
                            </Link>
                        ) : null}
                        <RefreshButton
                            variant="outline"
                            label={t('common:actions.refresh')}
                            onRefresh={() => void fetchExecutions()}
                            isFetching={isLoading}
                        />
                        {resolveCapabilityFlag(capabilities, 'can_export_csv') ? (
                            <Button
                                variant="outline"
                                isLoading={isCsvExporting}
                                onClick={() => void downloadCsv(resultFilter || undefined)}
                            >
                                <Sheet aria-hidden="true" />
                                {t('audit_trail.export_csv')}
                            </Button>
                        ) : null}
                    </>
                )}
            />

            {outcome.kind === 'stale-with-error' ? (
                <ErrorState
                    variant="banner"
                    message={translateUiMessage(t, outcome.errorKey)}
                    onRetry={() => void fetchExecutions()}
                    retryLabel={t('common:actions.retry')}
                    isRetrying={outcome.isRetrying}
                />
            ) : null}

            {csvError ? (
                <ErrorState
                    variant="banner"
                    message={t('common:export.errors.failed')}
                    onRetry={() => void downloadCsv(csvError.result)}
                    retryLabel={t('common:actions.retry')}
                />
            ) : null}

            <Card padding="compact" className="flex flex-wrap items-center gap-4">
                <Filter aria-hidden="true" className="h-4 w-4 shrink-0 text-muted-foreground" />
                <Field label={t('audit_trail.columns.result')} labelVisuallyHidden className="min-w-[14rem] flex-1">
                    {(field) => (
                        <ThemedSelect
                            {...field}
                            value={resultFilter}
                            onValueChange={(value) => setView(value)}
                            placeholder={t('audit_trail.all_results')}
                            allowEmpty
                            emptyLabel={t('audit_trail.all_results')}
                            className="w-full"
                            options={[
                                { value: 'passed', label: t('results.passed') },
                                { value: 'failed', label: t('results.failed') },
                                { value: 'warning', label: t('executions.issues_found') },
                                { value: 'not_applicable', label: t('results.not_applicable') },
                            ]}
                        />
                    )}
                </Field>
                <div className="flex items-center gap-2 text-xs font-bold text-muted-foreground">
                    <ClipboardCheck aria-hidden="true" className="h-4 w-4" />
                    {t('audit_trail.total_records', { count: totalCount })}
                </div>
            </Card>

            <Card padding="none" className="overflow-hidden">
                <Table bounded density="compact">
                    <THead className={STICKY_HEADER_CLASS}>
                        <TR>
                            <TH>{t('audit_trail.columns.date_time')}</TH>
                            <TH className={PINNED_NAME_CLASS}>{t('audit_trail.columns.control')}</TH>
                            <TH align="center">{t('audit_trail.columns.result')}</TH>
                            <TH>{t('audit_trail.columns.owner')}</TH>
                            <TH>{t('audit_trail.columns.risk')}</TH>
                            <TH>{t('audit_trail.columns.executor')}</TH>
                            <TH>{t('audit_trail.columns.key_finding')}</TH>
                        </TR>
                    </THead>
                    <TBody key={resultFilter}>
                        {isLoading ? (
                            <TR>
                                <TD colSpan={7} className="p-0">
                                    <LoadingState
                                        label={t('common:loading.data')}
                                        skeleton={(
                                            <div className="divide-y divide-border">
                                                {Array.from({ length: AUDIT_TRAIL_SKELETON_ROWS }, (_, i) => (
                                                    <div key={`skeleton-${i}`} className="px-6 py-6">
                                                        <Skeleton className="h-4 w-full max-w-3xl" />
                                                    </div>
                                                ))}
                                            </div>
                                        )}
                                    />
                                </TD>
                            </TR>
                        ) : outcome.kind === 'empty' ? (
                            <TR>
                                <TD colSpan={7} className="p-0">
                                    <EmptyState
                                        layout="section"
                                        kind={resultFilter ? 'no-results' : 'no-data'}
                                        icon={History}
                                        title={t('common:empty.no_executions')}
                                        description={t('audit_trail.no_records_help')}
                                    />
                                </TD>
                            </TR>
                        ) : (
                            executions.map((exec) => {
                                const resultMeta = getExecutionResultMeta(exec.result);
                                const controlName = exec.control_name || exec.control?.name || t('common:fallbacks.unknown_control');
                                return (
                                    <TR
                                        key={exec.id}
                                        className="group cursor-pointer"
                                        data-register-row={exec.id}
                                        onClick={() => navigate(`/controls/${exec.control_id}`, { state: reportState })}
                                    >
                                        <TD>
                                            <div className="flex flex-col">
                                                <span className="text-sm font-bold text-foreground mb-0.5">
                                                    {format.date(exec.executed_at)}
                                                </span>
                                                <span className="text-xs font-bold text-muted-foreground">
                                                    {format.time(exec.executed_at)}
                                                </span>
                                            </div>
                                        </TD>
                                        <TD className={PINNED_NAME_CLASS}>
                                            <Link
                                                to={`/controls/${exec.control_id}`}
                                                state={reportState}
                                                data-row-detail=""
                                                onClick={(event) => event.stopPropagation()}
                                                aria-label={t('audit_trail.open_control', { name: controlName })}
                                                className="block max-w-[200px] text-sm font-bold text-foreground underline underline-offset-4 group-hover:text-accent-text focus-ring"
                                            >
                                                {controlName}
                                            </Link>
                                        </TD>
                                        <TD align="center">
                                            <Badge tone={resultMeta.tone} icon={resultMeta.icon}>
                                                {t(resultMeta.labelKey)}
                                            </Badge>
                                        </TD>
                                        <TD>
                                            <div className="flex items-center gap-2">
                                                <Shield aria-hidden="true" className="h-3 w-3 text-muted-foreground" />
                                                <span className="text-xs font-bold text-muted-foreground">{exec.control_owner_name || t('common:fallbacks.unassigned')}</span>
                                            </div>
                                        </TD>
                                        <TD>
                                            <div className="flex flex-col gap-1">
                                                {exec.linked_risks && exec.linked_risks.length > 0 ? (
                                                    exec.linked_risks.map((risk, i) => (
                                                        <div key={i} className="flex items-center gap-1.5">
                                                            <Target aria-hidden="true" className="h-3 w-3 text-destructive/70" />
                                                            <span className="text-xs font-medium text-muted-foreground">{risk}</span>
                                                        </div>
                                                    ))
                                                ) : (
                                                    <span className="text-xs text-muted-foreground italic">{t('common:empty.no_linked_risks')}</span>
                                                )}
                                            </div>
                                        </TD>
                                        <TD>
                                            <div className="flex items-center gap-2">
                                                <div className="flex h-6 w-6 items-center justify-center rounded-full border border-accent/20 bg-accent/10 text-accent-text">
                                                    <User aria-hidden="true" className="h-3 w-3" />
                                                </div>
                                                <span className="text-xs font-bold text-muted-foreground">{exec.executed_by_name || exec.executed_by?.name || t('common:fallbacks.system')}</span>
                                            </div>
                                        </TD>
                                        <TD>
                                            <p className="text-xs text-muted-foreground font-medium line-clamp-1 italic max-w-xs">
                                                "{exec.findings || t('audit_trail.no_findings')}"
                                            </p>
                                        </TD>
                                    </TR>
                                );
                            })
                        )}
                    </TBody>
                </Table>
            </Card>

            {/* Pagination */}
            <Pagination
                currentPage={currentPage}
                totalPages={Math.ceil(totalCount / limit) || 1}
                totalItems={totalCount}
                itemsPerPage={limit}
                onPageChange={(value) => setView(resultFilter, value)}
            />
        </PageContainer>
    );
}

export default AuditTrailPage;
