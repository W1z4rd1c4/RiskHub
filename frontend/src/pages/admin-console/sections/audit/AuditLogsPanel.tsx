import { useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { FileDown, RefreshCw } from 'lucide-react';

import { ThemedSelect } from '@/components/ui/ThemedSelect';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Field } from '@/components/ui/field';
import { ErrorState, LoadingState } from '@/components/ui/state';
import { useFormat, useTranslation } from '@/i18n/hooks';
import { resolveCapabilityFlag } from '@/lib/capabilities';
import { adminKeys } from '@/lib/queryKeys';
import { cn } from '@/lib/utils';
import { adminApi } from '@/services/adminApi';
import { lookupApi } from '@/services/lookupApi';

import { AuditDetailsModal } from './AuditDetailsModal';
import { AuditLogsTable } from './AuditLogsTable';
import { exportAuditLogsToCsv, exportAuditLogsToJson } from './auditExport';
import { formatAuditEvent, getAuditEventTypes } from './auditPresentation';
import { LogSettingsPanel } from './LogSettingsPanel';
import { CardTitle } from '@/components/ui/card';

const AUDIT_USER_LOOKUP_CHUNK_SIZE = 200;

export function AuditLogsPanel() {
    const { t } = useTranslation('admin');
    const format = useFormat();
    const queryClient = useQueryClient();
    const [lines, setLines] = useState<number>(100);
    const [eventFilter, setEventFilter] = useState<string>('');
    const [autoRefresh, setAutoRefresh] = useState(false);
    const [eventVocabularyState, setEventVocabularyState] = useState<{
        lines: number;
        eventTypes: string[];
    }>({ lines, eventTypes: [] });
    const [selectedLogExtra, setSelectedLogExtra] = useState<Record<string, unknown> | null>(null);

    const isFiltered = eventFilter !== '';
    const {
        data: eventVocabulary,
        isError: isEventVocabularyError,
        isFetching: isFetchingVocabulary,
        refetch: refetchEventVocabulary,
    } = useQuery({
        queryKey: adminKeys.auditLogEventTypes(lines),
        queryFn: async () => {
            const response = await adminApi.getAuditLogs({ lines, event_type: undefined });
            queryClient.setQueryData(adminKeys.auditLogs(lines, ''), response);
            return response;
        },
        enabled: isFiltered,
        refetchInterval: autoRefresh && isFiltered ? 5000 : false,
    });

    const { data, isError, isFetching, isLoading, refetch: refetchLogs } = useQuery({
        queryKey: adminKeys.auditLogs(lines, eventFilter),
        queryFn: async () => {
            const response = await adminApi.getAuditLogs({ lines, event_type: eventFilter || undefined });
            if (!eventFilter) {
                queryClient.setQueryData(adminKeys.auditLogEventTypes(lines), response);
            }
            return response;
        },
        refetchInterval: autoRefresh ? 5000 : false,
    });
    const isRefreshing = isFetching || isFetchingVocabulary;
    const logs = useMemo(() => data?.entries || [], [data?.entries]);
    const eventTypes = useMemo(() => {
        if (!isFiltered && data) {
            return getAuditEventTypes(data.entries);
        }
        if (isFiltered && eventVocabulary) {
            return getAuditEventTypes(eventVocabulary.entries);
        }
        if (eventVocabularyState.lines === lines && eventVocabularyState.eventTypes.length > 0) {
            return eventVocabularyState.eventTypes;
        }
        if (isFiltered && isEventVocabularyError && data) {
            return getAuditEventTypes(data.entries);
        }
        return [];
    }, [data, eventVocabulary, eventVocabularyState, isEventVocabularyError, isFiltered, lines]);
    useEffect(() => {
        if (!isFiltered && data) {
            setEventVocabularyState({
                lines,
                eventTypes: getAuditEventTypes(data.entries),
            });
            return;
        }
        if (isFiltered && eventVocabulary) {
            setEventVocabularyState({
                lines,
                eventTypes: getAuditEventTypes(eventVocabulary.entries),
            });
        }
    }, [data, eventVocabulary, isFiltered, lines]);
    const auditUserIds = useMemo(
        () => [...new Set(logs.map((log) => log.user_id).filter((userId): userId is number => userId !== null))]
            .sort((a, b) => a - b),
        [logs],
    );
    const { data: auditUsers } = useQuery({
        queryKey: adminKeys.auditLogUsers(auditUserIds),
        queryFn: async () => {
            const chunks = [];
            for (let index = 0; index < auditUserIds.length; index += AUDIT_USER_LOOKUP_CHUNK_SIZE) {
                chunks.push(auditUserIds.slice(index, index + AUDIT_USER_LOOKUP_CHUNK_SIZE));
            }
            const batches = await Promise.all(
                chunks.map((ids) => lookupApi.getUsers({ ids, include_inactive: true })),
            );
            return batches.flat();
        },
        enabled: auditUserIds.length > 0,
    });
    const auditUserNameById = useMemo(
        () => new Map((auditUsers ?? []).map((user) => [user.id, user.name])),
        [auditUsers],
    );
    const { data: capabilities } = useQuery({
        queryKey: adminKeys.capabilities(),
        queryFn: () => adminApi.getCapabilities(),
    });

    if (isLoading && !data && !eventVocabulary && eventTypes.length === 0) {
        return <LoadingState label={t('application_logs.loading')} />;
    }

    const canExportLoadedAuditLogs = resolveCapabilityFlag(capabilities, 'can_export_loaded_audit_logs');
    const canUpdateLogConfig = resolveCapabilityFlag(capabilities, 'can_update_log_config');

    return (
        <div className="space-y-4">
            <LogSettingsPanel canUpdateLogConfig={canUpdateLogConfig} />

            <div className="flex flex-wrap items-center justify-between gap-4 py-2">
                <div className="flex items-center gap-4">
                    <CardTitle as="h2">{t('audit.event_feed')}</CardTitle>
                    <div className="flex items-center gap-2 rounded-full border border-border bg-tint/5 px-3 py-1">
                        <div aria-hidden="true" className={cn('w-2 h-2 rounded-full', autoRefresh ? 'bg-success animate-pulse' : 'bg-muted-foreground')} />
                        <Field layout="inline" label={t('audit.live')} className="items-center gap-2" labelClassName="text-xs text-muted-foreground">
                            {(field) => (
                                <Checkbox
                                    {...field}
                                    checked={autoRefresh}
                                    onCheckedChange={setAutoRefresh}
                                />
                            )}
                        </Field>
                    </div>
                </div>

                <div className="flex items-center gap-3">
                    <ThemedSelect
                        triggerAriaLabel={t('audit.all_events')}
                        value={eventFilter}
                        onValueChange={setEventFilter}
                        placeholder={t('audit.all_events')}
                        allowEmpty
                        emptyLabel={t('audit.all_events')}
                        options={eventTypes.map((type) => ({ value: type, label: formatAuditEvent(type, type, t) }))}
                    />

                    <ThemedSelect
                        triggerAriaLabel={t('audit.last_n', { count: lines })}
                        value={lines.toString()}
                        onValueChange={(value) => setLines(parseInt(value))}
                        options={[
                            { value: '50', label: t('audit.last_n', { count: 50 }) },
                            { value: '100', label: t('audit.last_n', { count: 100 }) },
                            { value: '200', label: t('audit.last_n', { count: 200 }) },
                            { value: '500', label: t('audit.last_n', { count: 500 }) },
                        ]}
                    />

                    {canExportLoadedAuditLogs && (
                        <div className="flex gap-2">
                            <Button
                                type="button"
                                variant="secondary"
                                onClick={() => exportAuditLogsToCsv(logs)}
                                title={t('console.export_csv')}
                            >
                                <FileDown className="h-4 w-4" aria-hidden="true" />
                                CSV
                            </Button>
                            <Button
                                type="button"
                                variant="secondary"
                                onClick={() => exportAuditLogsToJson(logs)}
                                title={t('console.export_json')}
                            >
                                <FileDown className="h-4 w-4" aria-hidden="true" />
                                JSON
                            </Button>
                        </div>
                    )}

                    <Button
                        type="button"
                        variant="secondary"
                        size="icon"
                        onClick={() => void Promise.all(
                            isFiltered ? [refetchLogs(), refetchEventVocabulary()] : [refetchLogs()],
                        )}
                        isLoading={isRefreshing}
                        title={t('console.manual_refresh')}
                        aria-label={t('console.manual_refresh')}
                    >
                        {!isRefreshing ? <RefreshCw className="h-4 w-4" aria-hidden="true" /> : null}
                    </Button>
                </div>
            </div>

            {/* GAP-C-11: a failed feed is an error with retry, never "no audit events". */}
            {isError && !data ? (
                <ErrorState
                    title={t('audit.event_feed')}
                    onRetry={() => void refetchLogs()}
                    isRetrying={isFetching}
                />
            ) : (
                <>
                    {isError ? (
                        <ErrorState variant="banner" onRetry={() => void refetchLogs()} isRetrying={isFetching} />
                    ) : null}
                    <AuditLogsTable
                        logs={logs}
                        regionLabel={t('audit.event_feed')}
                        language={format.locale}
                        resolveUserName={(userId) => auditUserNameById.get(userId)}
                        t={t}
                        onViewDetails={setSelectedLogExtra}
                    />
                </>
            )}

            <AuditDetailsModal extra={selectedLogExtra} onClose={() => setSelectedLogExtra(null)} />
        </div>
    );
}
