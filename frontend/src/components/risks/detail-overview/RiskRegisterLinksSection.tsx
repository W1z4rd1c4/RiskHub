import { useOwnedGovernedMutation } from '@/hooks/useOwnedGovernedMutation';
import { useGovernedReasonRequirement } from '@/hooks/useGovernedReasonRequirement';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { UseQueryResult } from '@tanstack/react-query';
import { Flame, Plus, Server, Unlink, Workflow } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { ConfirmDialog } from '@/components/ConfirmDialog';
import { linkSearchState, selectedLinkTarget, type LinkSearchState } from '@/lib/linkLookup';
import { SearchableEntitySelect } from '@/components/ui/SearchableEntitySelect';
import { TableErrorState } from '@/components/tables/tableError/TableErrorState';
import { GovernedMutationReasonDialog } from '@/components/approvals/GovernedMutationReasonDialog';
import { useApprovalQueued } from '@/hooks/useApprovalQueued';
import { useDebouncedValue } from '@/hooks/useDebouncedValue';
import { useFeedback } from '@/hooks/useFeedback';
import { Button } from '@/components/ui/button';
import { Card, CardHeader, CardTitle } from '@/components/ui/card';
import { InlineMessage } from '@/components/ui/inline-message';
import { useTranslation } from '@/i18n/hooks';
import { LoadingState } from '@/components/ui/state';
import { ictRegisterKeys } from '@/lib/queryKeys';
import { logError } from '@/services/logger';
import { assetApi } from '@/services/assetApi';
import { processApi } from '@/services/processApi';
import { riskRegisterLinksApi, threatApi } from '@/services/threatApi';
import type { Risk } from '@/types/risk';
import { isSingleRecordUnavailableError } from '@/services/apiClient';
import {
    processBusinessEditBlocked,
} from '@/pages/processes/processProtectedEdit';

import {
    buildRegisterLinkOptions,
    canDeleteRegisterLink,
    parseRegisterLinkTargetId,
    registerLinkRowName,
} from './riskRegisterLinksPresentation';

interface RiskRegisterLinksSectionProps {
    risk: Risk;
    canManageLinks: boolean;
}

interface LinkBlockProps {
    icon: LucideIcon;
    iconClass: string;
    title: string;
    emptyLabel: string;
    selectPlaceholder: string;
    addLabel: string;
    removeLabel: string;
    testIdPrefix: string;
    canManageLinks: boolean;
    rows: Array<{ id: number; name: string; canDelete: boolean; processEditBlocked?: boolean }>;
    options: Array<{ value: string; label: string; disabled?: boolean }>;
    linkSearch: LinkSearchState;
    searchValue: string;
    onSearchChange: (value: string) => void;
    onAdd: (targetId: number) => void;
    onRemove: (linkId: number) => void;
    isAddPending: boolean;
    processBlockedLabel?: string;
}

interface LinkLaneProps<T> {
    children: ReactNode;
    isProtectedUnavailable: boolean;
    query: UseQueryResult<T>;
    testId: string;
}

function useRegisterLinkLane<T>(
    ownerId: number,
    queryKey: readonly unknown[],
    request: (signal: AbortSignal) => Promise<T>,
) {
    const queryClient = useQueryClient();
    const [denied, setDenied] = useState(false);
    const unavailableRef = useRef(false);
    const recoveredOwnerRef = useRef<number | null>(null);
    const query = useQuery({
        queryKey,
        queryFn: async ({ signal }) => {
            try {
                return await request(signal);
            } catch (error) {
                if (isSingleRecordUnavailableError(error)) {
                    queryClient.setQueryData(queryKey, []);
                }
                throw error;
            }
        },
        retry: false,
    });
    const isProtectedUnavailable = denied
        || query.isError && isSingleRecordUnavailableError(query.error);

    useEffect(() => {
        setDenied(false);
        unavailableRef.current = false;
        recoveredOwnerRef.current = null;
    }, [ownerId]);

    const { data, fetchStatus, isPending, refetch } = query;
    const needsCancelledReadReplacement = isPending
        && fetchStatus === 'idle'
        && data === undefined;

    useEffect(() => {
        if (!needsCancelledReadReplacement || recoveredOwnerRef.current === ownerId) return;
        recoveredOwnerRef.current = ownerId;
        void refetch();
    }, [needsCancelledReadReplacement, ownerId, refetch]);

    useEffect(() => {
        if (query.isError && isSingleRecordUnavailableError(query.error)) {
            setDenied(true);
        } else if (query.isSuccess) {
            setDenied(false);
        }
    }, [query.error, query.isError, query.isSuccess]);

    useEffect(() => {
        unavailableRef.current = isProtectedUnavailable;
    }, [isProtectedUnavailable]);

    return { isProtectedUnavailable, query, unavailableRef };
}

function LinkLane<T>({ children, isProtectedUnavailable, query, testId }: LinkLaneProps<T>) {
    const { t } = useTranslation('common');
    const hasCachedData = query.data !== undefined;

    if (query.isPending && !hasCachedData) {
        return <LoadingState />;
    }

    if (isProtectedUnavailable || query.isError && !hasCachedData) {
        return (
            <TableErrorState
                testId={testId}
                message={t('common:errors.load_failed')}
                onRetry={isProtectedUnavailable ? undefined : () => void query.refetch()}
            />
        );
    }

    return (
        <>
            {query.isError ? (
                <TableErrorState
                    variant="banner"
                    testId={testId}
                    message={t('common:detail_load.stale_description')}
                    onRetry={() => void query.refetch()}
                    isRetrying={query.isFetching}
                />
            ) : null}
            {children}
        </>
    );
}

function LinkBlock({
    icon: Icon,
    iconClass,
    title,
    emptyLabel,
    selectPlaceholder,
    addLabel,
    removeLabel,
    testIdPrefix,
    canManageLinks,
    rows,
    options,
    linkSearch,
    searchValue,
    onSearchChange,
    onAdd,
    onRemove,
    isAddPending,
    processBlockedLabel,
}: LinkBlockProps) {
    const { t } = useTranslation('common');
    const [targetToLink, setTargetToLink] = useState('');
    const target = selectedLinkTarget(linkSearch, options, targetToLink);
    const targetId = target ? parseRegisterLinkTargetId(target.value) : null;
    const selectedTargetBlocked = options.some(
        (option) => option.value === targetToLink && option.disabled === true,
    );

    return (
        <div className="space-y-4" data-testid={`${testIdPrefix}-block`}>
            <div className="flex items-center gap-2">
                <Icon aria-hidden="true" className={`h-4 w-4 ${iconClass}`} />
                <CardTitle as="h3">{title}</CardTitle>
            </div>
            {rows.length === 0 ? (
                <p className="text-xs text-muted-foreground">{emptyLabel}</p>
            ) : (
                <ul className="space-y-2" data-testid={`${testIdPrefix}-rows`}>
                    {rows.map((row) => (
                        <li
                            key={row.id}
                            className="flex flex-wrap items-center justify-between gap-3 bg-tint/5 border border-border rounded-xl px-4 py-2.5"
                        >
                            <span className="text-sm font-bold text-foreground truncate">{row.name}</span>
                            {row.processEditBlocked && processBlockedLabel ? (
                                <p className="text-xs font-medium text-warning-text">{processBlockedLabel}</p>
                            ) : null}
                            {canManageLinks && row.canDelete ? (
                                <Button
                                    variant="ghost"
                                    size="iconCompact"
                                    disabled={row.processEditBlocked}
                                    data-testid={`${testIdPrefix}-remove-${row.id}`}
                                    onClick={() => onRemove(row.id)}
                                    aria-label={t('common:links.remove_named', { name: row.name })}
                                    className="text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
                                    title={row.processEditBlocked && processBlockedLabel
                                        ? processBlockedLabel
                                        : removeLabel}
                                >
                                    <Unlink aria-hidden="true" />
                                </Button>
                            ) : null}
                        </li>
                    ))}
                </ul>
            )}
            {canManageLinks ? (
                <div className="grid grid-cols-1 md:grid-cols-4 gap-3 items-end">
                    <div className="md:col-span-3">
                        <SearchableEntitySelect
                            value={targetToLink}
                            onValueChange={setTargetToLink}
                            options={options}
                            placeholder={selectPlaceholder}
                            linkSearch={linkSearch}
                            disabled={isAddPending}
                            searchValue={searchValue}
                            onSearchChange={onSearchChange}
                            triggerTestId={`${testIdPrefix}-select`}
                        />
                    </div>
                    <Button
                        variant="accent"
                        data-testid={`${testIdPrefix}-add`}
                        disabled={targetId === null || selectedTargetBlocked || isAddPending}
                        onClick={() => {
                            if (targetId !== null) {
                                onAdd(targetId);
                                setTargetToLink('');
                            }
                        }}
                    >
                        <Plus aria-hidden="true" />
                        {addLabel}
                    </Button>
                    {selectedTargetBlocked && processBlockedLabel ? (
                        <p className="md:col-span-4 text-xs font-medium text-warning-text">
                            {processBlockedLabel}
                        </p>
                    ) : null}
                </div>
            ) : null}
        </div>
    );
}

/** ICT Register link sections on the Risk detail: Threats, Processes, Assets (issue #47). */
function RiskRegisterLinksSectionContent({ risk, canManageLinks }: RiskRegisterLinksSectionProps) {
    const { t } = useTranslation(['risks', 'common']);
    const queryClient = useQueryClient();
    const feedback = useFeedback();
    // D12 / PM-2: an approval-routed link change keeps the user on the risk
    // with the pending notice plus a success toast.
    const announceApprovalQueued = useApprovalQueued();
    const [linkError, setLinkError] = useState<string | null>(null);
    // GAP-C-01 (R3-02): threat link removal is confirmed first (D10 unlink).
    const [pendingThreatRemoval, setPendingThreatRemoval] = useState<{ linkId: number; name: string } | null>(null);
    const [pendingProcessAction, setPendingProcessAction] = useState<
        { kind: 'add'; processId: number } | { kind: 'remove'; linkId: number } | null
    >(null);
    const [pendingAssetAction, setPendingAssetAction] = useState<
        { kind: 'add'; assetId: number } | { kind: 'remove'; linkId: number } | null
    >(null);
    const [threatSearch, setThreatSearch] = useState('');
    const [processSearch, setProcessSearch] = useState('');
    const [assetSearch, setAssetSearch] = useState('');
    const ownerRef = useRef<number | null>(risk.id);
    const debouncedThreatSearch = useDebouncedValue(threatSearch);
    const debouncedProcessSearch = useDebouncedValue(processSearch);
    const debouncedAssetSearch = useDebouncedValue(assetSearch);

    useEffect(() => {
        ownerRef.current = risk.id;
        setLinkError(null);
        setPendingProcessAction(null);
        setPendingAssetAction(null);
        setPendingThreatRemoval(null);

        return () => {
            ownerRef.current = null;
        };
    }, [risk.id]);

    const threatLinksLane = useRegisterLinkLane(
        risk.id,
        ictRegisterKeys.riskThreatLinks(risk.id),
        (signal) => riskRegisterLinksApi.getThreatLinks(risk.id, { signal }),
    );
    const processLinksLane = useRegisterLinkLane(
        risk.id,
        ictRegisterKeys.riskProcessLinks(risk.id),
        (signal) => riskRegisterLinksApi.getProcessLinks(risk.id, { signal }),
    );
    const assetLinksLane = useRegisterLinkLane(
        risk.id,
        ictRegisterKeys.riskAssetLinks(risk.id),
        (signal) => riskRegisterLinksApi.getAssetLinks(risk.id, { signal }),
    );
    const threatLinksQuery = threatLinksLane.query;
    const processLinksQuery = processLinksLane.query;
    const assetLinksQuery = assetLinksLane.query;
    const threatLinksProtectedUnavailable = threatLinksLane.isProtectedUnavailable;
    const processLinksProtectedUnavailable = processLinksLane.isProtectedUnavailable;
    const assetLinksProtectedUnavailable = assetLinksLane.isProtectedUnavailable;

    useEffect(() => {
        if (processLinksProtectedUnavailable) setPendingProcessAction(null);
    }, [processLinksProtectedUnavailable]);

    useEffect(() => {
        if (assetLinksProtectedUnavailable) setPendingAssetAction(null);
    }, [assetLinksProtectedUnavailable]);

    const threatOptionsQuery = useQuery({
        queryKey: ictRegisterKeys.threatOptions(debouncedThreatSearch),
        queryFn: ({ signal }) =>
            threatApi.getThreats({
                offset: 0,
                limit: 100,
                search: debouncedThreatSearch.trim() || undefined,
            }, { signal }),
        staleTime: 60_000,
        enabled: canManageLinks,
    });
    const processOptionsQuery = useQuery({
        queryKey: ictRegisterKeys.processOptions(debouncedProcessSearch),
        queryFn: ({ signal }) =>
            processApi.getProcesses({
                offset: 0,
                limit: 100,
                search: debouncedProcessSearch.trim() || undefined,
            }, { signal }),
        staleTime: 60_000,
        enabled: canManageLinks,
    });
    const assetOptionsQuery = useQuery({
        queryKey: ictRegisterKeys.assetOptions(debouncedAssetSearch),
        queryFn: ({ signal }) =>
            assetApi.getAssets({
                offset: 0,
                limit: 100,
                search: debouncedAssetSearch.trim() || undefined,
            }, { signal }),
        staleTime: 60_000,
        enabled: canManageLinks,
    });

    const handleMutationError = (mutationError: unknown, ownerId: number) => {
        if (ownerRef.current !== ownerId) return;
        logError('Risk register link mutation failed:', mutationError);
        setLinkError(t('register_links.errors.mutation_failed'));
    };

    const invalidateOwnedLinks = async (ownerId: number, queryKey: readonly unknown[]) => {
        if (ownerRef.current !== ownerId) return;
        setLinkError(null);
        await queryClient.invalidateQueries({ queryKey });
    };

    const addThreatLink = useOwnedGovernedMutation(risk.id, {
        mutationFn: ({ ownerId, threatId }: { ownerId: number; threatId: number }) =>
            riskRegisterLinksApi.addThreatLink(ownerId, threatId),
        onSuccess: (_result, { ownerId }) => {
            if (ownerRef.current !== ownerId || threatLinksLane.unavailableRef.current) return;
            setThreatSearch('');
            return invalidateOwnedLinks(ownerId, ictRegisterKeys.riskThreatLinks(ownerId));
        },
        onError: (error, { ownerId }) => {
            if (!threatLinksLane.unavailableRef.current) handleMutationError(error, ownerId);
        },
    });
    const removeThreatLink = useOwnedGovernedMutation(risk.id, {
        mutationFn: ({ linkId, ownerId }: { linkId: number; ownerId: number }) =>
            riskRegisterLinksApi.removeThreatLink(ownerId, linkId),
        onSuccess: (_result, { ownerId }) => {
            if (ownerRef.current !== ownerId || threatLinksLane.unavailableRef.current) return;
            setPendingThreatRemoval(null);
            feedback.success({ title: t('common:outcome.link_removed') });
            return invalidateOwnedLinks(ownerId, ictRegisterKeys.riskThreatLinks(ownerId));
        },
        // The failure is shown inside the open removal confirmation.
        onError: (error) => logError('Risk threat link removal failed:', error),
    });
    const addProcessLink = useOwnedGovernedMutation(risk.id, {
        mutationFn: ({ ownerId, processId, reason }: { ownerId: number; processId: number; reason: string }) =>
            riskRegisterLinksApi.addProcessLink(ownerId, processId, reason),
        onSuccess: async (outcome, { ownerId }) => {
            if (ownerRef.current !== ownerId || processLinksLane.unavailableRef.current) return;
            setPendingProcessAction(null);
            setProcessSearch('');
            if (outcome.kind === 'pending') {
                announceApprovalQueued({ approvalId: outcome.approvalId });
                return;
            }
            await invalidateOwnedLinks(ownerId, ictRegisterKeys.riskProcessLinks(ownerId));
        },
        onError: (error, { ownerId }) => {
            if (!processLinksLane.unavailableRef.current) handleMutationError(error, ownerId);
        },
    });
    const removeProcessLink = useOwnedGovernedMutation(risk.id, {
        mutationFn: ({ linkId, ownerId, reason }: { linkId: number; ownerId: number; reason: string }) =>
            riskRegisterLinksApi.removeProcessLink(ownerId, linkId, reason),
        onSuccess: async (outcome, { ownerId }) => {
            if (ownerRef.current !== ownerId || processLinksLane.unavailableRef.current) return;
            setPendingProcessAction(null);
            if (outcome.kind === 'pending') {
                announceApprovalQueued({ approvalId: outcome.approvalId });
                return;
            }
            await invalidateOwnedLinks(ownerId, ictRegisterKeys.riskProcessLinks(ownerId));
        },
        onError: (error, { ownerId }) => {
            if (!processLinksLane.unavailableRef.current) handleMutationError(error, ownerId);
        },
    });
    const addAssetLink = useOwnedGovernedMutation(risk.id, {
        mutationFn: ({ assetId, ownerId, reason }: { assetId: number; ownerId: number; reason: string }) =>
            riskRegisterLinksApi.addAssetLink(ownerId, assetId, reason),
        onSuccess: async (outcome, { ownerId }) => {
            if (ownerRef.current !== ownerId || assetLinksLane.unavailableRef.current) return;
            setPendingAssetAction(null);
            setAssetSearch('');
            if (outcome.kind === 'pending') {
                announceApprovalQueued({ approvalId: outcome.approvalId });
                return;
            }
            await invalidateOwnedLinks(ownerId, ictRegisterKeys.riskAssetLinks(ownerId));
        },
        onError: (error, { ownerId }) => {
            if (!assetLinksLane.unavailableRef.current) handleMutationError(error, ownerId);
        },
    });
    const removeAssetLink = useOwnedGovernedMutation(risk.id, {
        mutationFn: ({ linkId, ownerId, reason }: { linkId: number; ownerId: number; reason: string }) =>
            riskRegisterLinksApi.removeAssetLink(ownerId, linkId, reason),
        onSuccess: async (outcome, { ownerId }) => {
            if (ownerRef.current !== ownerId || assetLinksLane.unavailableRef.current) return;
            setPendingAssetAction(null);
            if (outcome.kind === 'pending') {
                announceApprovalQueued({ approvalId: outcome.approvalId });
                return;
            }
            await invalidateOwnedLinks(ownerId, ictRegisterKeys.riskAssetLinks(ownerId));
        },
        onError: (error, { ownerId }) => {
            if (!assetLinksLane.unavailableRef.current) handleMutationError(error, ownerId);
        },
    });

    const threatLinks = threatLinksQuery.data ?? [];
    const processLinks = processLinksQuery.data ?? [];
    const assetLinks = assetLinksQuery.data ?? [];
    const pendingProcessId = pendingProcessAction?.kind === 'add'
        ? pendingProcessAction.processId
        : processLinks.find((link) => link.id === pendingProcessAction?.linkId)?.process_id;
    const pendingProcess = processOptionsQuery.data?.items.find(
        (candidate) => candidate.id === pendingProcessId,
    );
    const pendingAssetId = pendingAssetAction?.kind === 'add' ? pendingAssetAction.assetId
        : assetLinks.find((link) => link.id === pendingAssetAction?.linkId)?.asset_id;
    const threatSearchState = linkSearchState(threatSearch, debouncedThreatSearch, threatOptionsQuery);
    const threatOptions = buildRegisterLinkOptions(
        (threatOptionsQuery.data?.items ?? []).map((threat) => ({
            id: threat.id,
            label: threat.name,
            isArchived: threat.is_archived,
        })),
        new Set(threatLinks.map((link) => link.threat_id)),
    );
    const processSearchState = linkSearchState(processSearch, debouncedProcessSearch, processOptionsQuery);
    const processOptions = buildRegisterLinkOptions(
        (processOptionsQuery.data?.items ?? []).map((process) => ({
            id: process.id,
            label: processBusinessEditBlocked(process)
                ? `${process.l1_process} — ${t('processes:pending_change.badge')}`
                : process.l1_process,
            isArchived: process.is_archived,
            disabled: processBusinessEditBlocked(process),
        })),
        new Set(processLinks.map((link) => link.process_id)),
    );
    const assetSearchState = linkSearchState(assetSearch, debouncedAssetSearch, assetOptionsQuery);
    const assetOptions = buildRegisterLinkOptions(
        (assetOptionsQuery.data?.items ?? []).map((asset) => ({
            id: asset.id,
            label: asset.name,
            isArchived: asset.is_archived,
        })),
        new Set(assetLinks.map((link) => link.asset_id)),
    );
    const processTarget = selectedLinkTarget(processSearchState, processOptions, String(pendingProcessId));
    const assetTarget = selectedLinkTarget(assetSearchState, assetOptions, String(pendingAssetId));
    const processRequirement = useGovernedReasonRequirement([
        { kind: 'process', id: pendingProcessId, record: pendingProcess },
    ], pendingProcessAction !== null && !processLinksProtectedUnavailable);
    const assetRequirement = useGovernedReasonRequirement([
        { kind: 'asset', id: pendingAssetId, record: assetOptionsQuery.data?.items.find((row) => row.id === pendingAssetId) },
    ], pendingAssetAction !== null && !assetLinksProtectedUnavailable);


    return (
        <Card className="space-y-6" data-testid="risk-register-links-section">
            <CardHeader title={t('register_links.title')} divider />

            {linkError && pendingProcessAction === null && pendingAssetAction === null ? (
                <InlineMessage tone="danger">{linkError}</InlineMessage>
            ) : null}

            <LinkLane
                isProtectedUnavailable={threatLinksProtectedUnavailable}
                query={threatLinksQuery}
                testId="risk-threat-link-load-state"
            >
            <LinkBlock
                icon={Flame}
                iconClass="text-warning-text"
                title={t('register_links.threats.title')}
                emptyLabel={t('register_links.threats.empty')}
                selectPlaceholder={t('register_links.threats.select_placeholder')}
                addLabel={t('register_links.add')}
                removeLabel={t('register_links.remove')}
                testIdPrefix="risk-threat-link"
                canManageLinks={canManageLinks}
                rows={threatLinks.map((link) => ({
                    id: link.id,
                    name: registerLinkRowName(link.threat_name, t('common:fallbacks.unknown_threat')),
                    canDelete: canDeleteRegisterLink(link),
                }))}
                options={threatOptions}
                linkSearch={threatSearchState}
                searchValue={threatSearch}
                onSearchChange={setThreatSearch}
                onAdd={(threatId) => addThreatLink.mutate({ ownerId: risk.id, threatId })}
                onRemove={(linkId) => setPendingThreatRemoval({
                    linkId,
                    name: registerLinkRowName(
                        threatLinks.find((link) => link.id === linkId)?.threat_name,
                        t('common:fallbacks.unknown_threat'),
                    ),
                })}
                isAddPending={addThreatLink.isPending && addThreatLink.variables?.ownerId === risk.id}
            />
            </LinkLane>

            <LinkLane
                isProtectedUnavailable={processLinksProtectedUnavailable}
                query={processLinksQuery}
                testId="risk-process-link-load-state"
            >
            <LinkBlock
                icon={Workflow}
                iconClass="text-accent-text"
                title={t('register_links.processes.title')}
                emptyLabel={t('register_links.processes.empty')}
                selectPlaceholder={t('register_links.processes.select_placeholder')}
                addLabel={t('register_links.add')}
                removeLabel={t('register_links.remove')}
                testIdPrefix="risk-process-link"
                canManageLinks={canManageLinks}
                rows={processLinks.map((link) => ({
                    id: link.id,
                    name: registerLinkRowName(link.process_name, t('common:fallbacks.unknown_process')),
                    canDelete: canDeleteRegisterLink(link),
                    processEditBlocked: link.process_business_edit_blocked,
                }))}
                options={processOptions}
                linkSearch={processSearchState}
                searchValue={processSearch}
                onSearchChange={setProcessSearch}
                onAdd={(processId) => {
                    setLinkError(null);
                    setPendingProcessAction({ kind: 'add', processId });
                }}
                onRemove={(linkId) => {
                    setLinkError(null);
                    setPendingProcessAction({ kind: 'remove', linkId });
                }}
                isAddPending={addProcessLink.isPending && addProcessLink.variables?.ownerId === risk.id}
                processBlockedLabel={t('processes:pending_change.link_action_blocked')}
            />
            </LinkLane>

            <LinkLane
                isProtectedUnavailable={assetLinksProtectedUnavailable}
                query={assetLinksQuery}
                testId="risk-asset-link-load-state"
            >
            <LinkBlock
                icon={Server}
                iconClass="text-success-text"
                title={t('register_links.assets.title')}
                emptyLabel={t('register_links.assets.empty')}
                selectPlaceholder={t('register_links.assets.select_placeholder')}
                addLabel={t('register_links.add')}
                removeLabel={t('register_links.remove')}
                testIdPrefix="risk-asset-link"
                canManageLinks={canManageLinks}
                rows={assetLinks.map((link) => ({
                    id: link.id,
                    name: registerLinkRowName(link.asset_name, t('common:fallbacks.unknown_asset')),
                    canDelete: canDeleteRegisterLink(link),
                }))}
                options={assetOptions}
                linkSearch={assetSearchState}
                searchValue={assetSearch}
                onSearchChange={setAssetSearch}
                onAdd={(assetId) => {
                    setLinkError(null);
                    setPendingAssetAction({ kind: 'add', assetId });
                }}
                onRemove={(linkId) => {
                    setLinkError(null);
                    setPendingAssetAction({ kind: 'remove', linkId });
                }}
                isAddPending={addAssetLink.isPending && addAssetLink.variables?.ownerId === risk.id}
            />
            </LinkLane>
            <GovernedMutationReasonDialog
                isOpen={pendingProcessAction !== null && !processLinksProtectedUnavailable}
                linkSummary={pendingProcessAction?.kind === 'add'
                    ? processTarget ? `${risk.name} ↔ ${processTarget.label}` : null
                    : undefined}
                reasonRequirement={processRequirement}
                namespace="processes"
                kind={pendingProcessAction?.kind === 'remove' ? 'link_remove' : 'link_add'}
                isLoading={
                    addProcessLink.isPending && addProcessLink.variables?.ownerId === risk.id
                    || removeProcessLink.isPending && removeProcessLink.variables?.ownerId === risk.id
                }
                errorText={linkError}
                onClose={() => {
                    setPendingProcessAction(null);
                    setLinkError(null);
                }}
                onConfirm={(reason) => {
                    if (processLinksProtectedUnavailable) return;
                    if (pendingProcessAction?.kind === 'add' && processTarget) {
                        addProcessLink.mutate({ ownerId: risk.id, processId: pendingProcessAction.processId, reason });
                    } else if (pendingProcessAction?.kind === 'remove') {
                        removeProcessLink.mutate({ linkId: pendingProcessAction.linkId, ownerId: risk.id, reason });
                    }
                }}
            />
            <GovernedMutationReasonDialog
                isOpen={pendingAssetAction !== null && !assetLinksProtectedUnavailable}
                linkSummary={pendingAssetAction?.kind === 'add'
                    ? assetTarget ? `${risk.name} ↔ ${assetTarget.label}` : null
                    : undefined}
                reasonRequirement={assetRequirement}
                namespace="assets"
                kind={pendingAssetAction?.kind === 'remove' ? 'link_remove' : 'link_add'}
                isLoading={
                    addAssetLink.isPending && addAssetLink.variables?.ownerId === risk.id
                    || removeAssetLink.isPending && removeAssetLink.variables?.ownerId === risk.id
                }
                errorText={linkError}
                onClose={() => {
                    setPendingAssetAction(null);
                    setLinkError(null);
                }}
                onConfirm={(reason) => {
                    if (assetLinksProtectedUnavailable) return;
                    if (pendingAssetAction?.kind === 'add' && assetTarget) {
                        addAssetLink.mutate({ assetId: pendingAssetAction.assetId, ownerId: risk.id, reason });
                    } else if (pendingAssetAction?.kind === 'remove') {
                        removeAssetLink.mutate({ linkId: pendingAssetAction.linkId, ownerId: risk.id, reason });
                    }
                }}
            />
            <ConfirmDialog
                isOpen={pendingThreatRemoval !== null && !threatLinksProtectedUnavailable}
                onClose={() => setPendingThreatRemoval(null)}
                onConfirm={() => (pendingThreatRemoval
                    ? removeThreatLink.mutateAsync({ linkId: pendingThreatRemoval.linkId, ownerId: risk.id })
                    : undefined)}
                intent="unlink"
                entityName={pendingThreatRemoval?.name}
                isLoading={removeThreatLink.isPending && removeThreatLink.variables?.ownerId === risk.id}
            />
        </Card>
    );
}

/** Owner transitions remount draft state; in-flight effects remain generation-fenced. */
export function RiskRegisterLinksSection(props: RiskRegisterLinksSectionProps) {
    return <RiskRegisterLinksSectionContent key={props.risk.id} {...props} />;
}
