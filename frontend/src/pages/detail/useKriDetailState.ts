import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';

import type { KRIModalSaveResult } from '@/components/kri/KRIModal';
import { useApprovalQueued } from '@/hooks/useApprovalQueued';
import { useFeedback } from '@/hooks/useFeedback';
import { useTranslation } from '@/i18n/hooks';
import { parseUpdateResult } from '@/lib/approvalUi';
import { KRI_HISTORY_PAGE_SIZE } from '@/lib/kriHistory';
import { resolveCapabilityFlag } from '@/lib/capabilities';
import { ApiClientError, apiClient, isSingleRecordUnavailableError } from '@/services/apiClient';
import { kriApi } from '@/services/kriApi';
import { logError } from '@/services/logger';
import { riskApi } from '@/services/riskApi';
import type { KeyRiskIndicator, KRIHistoryCapabilities, KRIHistoryEntry } from '@/types/kri';
import type { Risk } from '@/types/risk';

import { useDetailQuery } from './useDetailQuery';
import { useKriRestore } from './useKriRestore';
import { useContentTabQuery } from '@/hooks/useContentTabQuery';
import { resolveCollectionOutcome, useCollectionDataState } from '@/pages/shared/collectionPageState';
import { isAbortError } from '@/services/api/requestRuntime';

export type KriDetailTabView = 'overview' | 'history';
export const kriDetailTabs = ['overview', 'history'] as const;

interface UseKriDetailStateArgs {
    rawId: string | undefined;
    returnTo: string;
}

export function useKriDetailState({ rawId, returnTo }: UseKriDetailStateArgs) {
    const navigate = useNavigate();
    const [historyParams, setHistoryParams] = useSearchParams();
    const requestedPage = Number(historyParams.get('history_page') ?? 1);
    const historyPage = Number.isSafeInteger(requestedPage) && requestedPage > 0
        && requestedPage <= Math.floor(Number.MAX_SAFE_INTEGER / KRI_HISTORY_PAGE_SIZE) ? requestedPage : 1;
    const historyPageRef = useRef(historyPage);
    useLayoutEffect(() => {
        historyPageRef.current = historyPage;
    }, [historyPage]);
    const setHistoryPage = useCallback((page: number) => {
        const next = new URLSearchParams(historyParams);
        if (page === 1) next.delete('history_page');
        else next.set('history_page', String(page));
        setHistoryParams(next);
    }, [historyParams, setHistoryParams]);
    const { t: tErrors } = useTranslation('errorKeys');
    const { t: tCommon } = useTranslation('common');
    const feedback = useFeedback();
    // D12 / PM-2: approval-routed archive and edit keep the user on the KRI
    // with the persistent pending notice plus a success toast.
    const announceApprovalQueued = useApprovalQueued();
    const [activeTab, setActiveTab] = useContentTabQuery<KriDetailTabView>({
        tabs: kriDetailTabs,
        defaultTab: 'overview',
    });
    const [historyAccessDenied, setHistoryAccessDenied] = useState(false);
    const {
        applyFailure: applyHistoryFailure,
        applySuccess: applyHistorySuccess,
        beginQuery: beginHistoryQuery,
        forQuery: historyForQuery,
        isLoading: historyRequestLoading,
        reset: resetHistory,
        setIsLoading: setIsLoadingHistory,
    } = useCollectionDataState<KRIHistoryEntry, KRIHistoryCapabilities>();
    const {
        applyFailure: applyLinkedRiskFailure,
        applySuccess: applyLinkedRiskSuccess,
        beginQuery: beginLinkedRiskQuery,
        items: linkedRisks,
        outcome: linkedRiskOutcome,
        reset: resetLinkedRisk,
        setIsLoading: setLinkedRiskLoading,
    } = useCollectionDataState<Risk>();
    const [isDeleteDialogOpen, setIsDeleteDialogOpen] = useState(false);
    const [isDeleting, setIsDeleting] = useState(false);
    const [deleteErrorKey, setDeleteErrorKey] = useState<string | null>(null);
    const [isEditModalOpen, setIsEditModalOpen] = useState(false);
    const [isIssueModalOpen, setIsIssueModalOpen] = useState(false);
    const [isValueModalOpen, setIsValueModalOpen] = useState(false);
    const [selectedHistoryEntry, setSelectedHistoryEntry] = useState<KRIHistoryEntry | null>(null);
    const historyControllerRef = useRef<AbortController | null>(null);
    const linkedRiskControllerRef = useRef<AbortController | null>(null);
    const historyStartedKeyRef = useRef<string | null>(null);
    const loadKRI = useCallback(
        (id: number, signal?: AbortSignal) => kriApi.getKRI(id, { include_archived: true }, { signal }),
        [],
    );

    const {
        isRetrying,
        loadOutcome,
        refetch: fetchKRI,
        resource: kri,
        resourceId: kriId,
        setResource,
        refetchOutcome,
    } = useDetailQuery<KeyRiskIndicator>({
        entity: 'kri',
        rawId,
        load: loadKRI,
    });
    const detailOwnerRef = useRef<number | null>(kriId);
    useLayoutEffect(() => {
        detailOwnerRef.current = kriId;
    }, [kriId]);
    const historySnapshot = historyForQuery(`${kriId}:${historyPage}`);
    const history = historySnapshot.items;
    const historyTotal = historySnapshot.totalCount;
    const historyCapabilities = historySnapshot.capabilities;
    const isLoadingHistory = !historySnapshot.isCurrentQuery || historyRequestLoading;
    const historyOutcome = resolveCollectionOutcome(historySnapshot, isLoadingHistory);
    const linkedRisk = linkedRisks[0] ?? null;

    useEffect(() => () => {
        detailOwnerRef.current = null;
        historyStartedKeyRef.current = null;
        historyControllerRef.current?.abort();
        linkedRiskControllerRef.current?.abort();
    }, []);

    const fetchLinkedRisk = useCallback(async (ownerId: number, riskId: number | null | undefined) => {
        linkedRiskControllerRef.current?.abort();
        const controller = new AbortController();
        linkedRiskControllerRef.current = controller;
        const queryIdentity = `${ownerId}:${riskId ?? 'none'}`;
        beginLinkedRiskQuery(queryIdentity);
        setLinkedRiskLoading(true);

        if (!riskId) {
            applyLinkedRiskSuccess(queryIdentity, {
                items: [],
                groups: [],
                capabilities: null,
                total: 0,
            });
            setLinkedRiskLoading(false);
            linkedRiskControllerRef.current = null;
            return;
        }

        try {
            const risk = await riskApi.getRisk(riskId, { signal: controller.signal });
            if (
                controller.signal.aborted
                || linkedRiskControllerRef.current !== controller
                || detailOwnerRef.current !== ownerId
            ) return;
            applyLinkedRiskSuccess(queryIdentity, {
                items: [risk],
                groups: [],
                capabilities: null,
                total: 1,
            });
        } catch (error) {
            if (
                isAbortError(error)
                || controller.signal.aborted
                || linkedRiskControllerRef.current !== controller
                || detailOwnerRef.current !== ownerId
            ) return;
            applyLinkedRiskFailure(error, {
                fallbackErrorKey: 'errorKeys.unexpected',
                isAccessDenied: isSingleRecordUnavailableError,
                toErrorKey: (failure) => apiClient.toUiMessageKey(failure),
            });
        } finally {
            if (linkedRiskControllerRef.current === controller && detailOwnerRef.current === ownerId) {
                linkedRiskControllerRef.current = null;
                setLinkedRiskLoading(false);
            }
        }
    }, [
        applyLinkedRiskFailure,
        applyLinkedRiskSuccess,
        beginLinkedRiskQuery,
        setLinkedRiskLoading,
    ]);

    const fetchHistory = useCallback(async (id: number) => {
        if (detailOwnerRef.current !== id || historyPageRef.current !== historyPage) return;
        historyControllerRef.current?.abort();
        const controller = new AbortController();
        historyControllerRef.current = controller;
        const page = historyPage;
        const queryIdentity = `${id}:${page}`;
        beginHistoryQuery(queryIdentity);
        setHistoryAccessDenied(false);
        setIsLoadingHistory(true);
        try {
            const response = await kriApi.getHistory(id, {
                page,
                size: KRI_HISTORY_PAGE_SIZE,
                include_archived: true,
                sort_by: 'period',
                sort_direction: 'desc',
            }, { signal: controller.signal });
            if (
                controller.signal.aborted
                || historyControllerRef.current !== controller
                || detailOwnerRef.current !== id
                || historyPageRef.current !== page
            ) return;
            applyHistorySuccess(queryIdentity, {
                items: response.items,
                groups: [],
                capabilities: response.capabilities ?? null,
                total: response.total,
            });
        } catch (error) {
            if (
                isAbortError(error)
                || controller.signal.aborted
                || historyControllerRef.current !== controller
                || detailOwnerRef.current !== id
                || historyPageRef.current !== page
            ) return;
            logError('Failed to fetch history.', error);
            setHistoryAccessDenied(error instanceof ApiClientError && error.status === 403);
            applyHistoryFailure(error, {
                fallbackErrorKey: 'errorKeys.unexpected',
                isAccessDenied: isSingleRecordUnavailableError,
                toErrorKey: (failure) => apiClient.toUiMessageKey(failure),
            });
        } finally {
            if (historyControllerRef.current === controller && detailOwnerRef.current === id && historyPageRef.current === page) {
                historyControllerRef.current = null;
                setIsLoadingHistory(false);
            }
        }
    }, [
        applyHistoryFailure,
        applyHistorySuccess,
        beginHistoryQuery,
        historyPage,
        setIsLoadingHistory,
    ]);

    const kriLoadedId = kri?.id ?? null;
    const kriRiskId = kri?.risk_id ?? null;
    const kriIsArchived = kri?.is_archived;
    const lastArchivedStateRef = useRef<boolean | undefined>(undefined);

    useEffect(() => {
        historyStartedKeyRef.current = null;
        lastArchivedStateRef.current = undefined;
        historyControllerRef.current?.abort();
        linkedRiskControllerRef.current?.abort();
        resetHistory();
        resetLinkedRisk();
        setIsDeleteDialogOpen(false);
        setIsDeleting(false);
        setDeleteErrorKey(null);
        setIsEditModalOpen(false);
        setIsIssueModalOpen(false);
        setIsValueModalOpen(false);
        setSelectedHistoryEntry(null);
    }, [kriId, resetHistory, resetLinkedRisk]);

    useEffect(() => {
        if (kriLoadedId === null) {
            return;
        }
        void fetchLinkedRisk(kriLoadedId, kriRiskId);
        return () => {
            linkedRiskControllerRef.current?.abort();
        };
    }, [fetchLinkedRisk, kriLoadedId, kriRiskId]);

    useEffect(() => {
        setSelectedHistoryEntry(null);
        if (kriId === null) {
            return;
        }
        if (loadOutcome === 'unavailable') {
            historyControllerRef.current?.abort();
            historyStartedKeyRef.current = null;
            return;
        }
        const requestKey = `${kriId}:${historyPage}`;
        if (historyStartedKeyRef.current === requestKey) {
            return;
        }
        historyStartedKeyRef.current = requestKey;
        void fetchHistory(kriId);
    }, [fetchHistory, historyPage, kriId, loadOutcome]);

    useEffect(() => {
        if (kriId === null || kriIsArchived === undefined) {
            return;
        }
        const previousArchived = lastArchivedStateRef.current;
        lastArchivedStateRef.current = kriIsArchived;
        if (previousArchived !== undefined && previousArchived !== kriIsArchived) {
            void fetchHistory(kriId);
        }
    }, [fetchHistory, kriId, kriIsArchived]);

    useEffect(() => {
        if (historyOutcome.kind === 'denied') {
            setSelectedHistoryEntry(null);
        }
    }, [historyOutcome.kind]);

    const handleDelete = useCallback(async (reason?: string) => {
        if (!kri) return;
        const ownerId = kri.id;
        const deleteReason = reason?.trim();
        if (!deleteReason) return;
        setIsDeleting(true);
        setDeleteErrorKey(null);
        try {
            const result = await kriApi.deleteKRI(ownerId, deleteReason);
            if (detailOwnerRef.current !== ownerId) return;
            const parsed = parseUpdateResult(result);
            setIsDeleteDialogOpen(false);
            if (parsed.kind === 'approval') {
                announceApprovalQueued({ approvalId: parsed.approvalId });
                return;
            }
            feedback.success({ title: tCommon('outcome.archived', { name: kri.metric_name }) });
            void navigate(returnTo);
        } catch (error) {
            if (detailOwnerRef.current !== ownerId) return;
            logError('Failed to delete KRI.', error);
            setDeleteErrorKey(apiClient.toUiMessageKey(error));
        } finally {
            if (detailOwnerRef.current === ownerId) {
                setIsDeleting(false);
            }
        }
    }, [announceApprovalQueued, feedback, kri, navigate, returnTo, tCommon]);

    const restoreState = useKriRestore({ kri, resourceId: kriId, setResource, refresh: refetchOutcome });

    const handleSave = useCallback(async (
        data: Partial<KeyRiskIndicator>,
        vendorIds: number[],
    ): Promise<KRIModalSaveResult> => {
        if (!kri) {
            throw new Error(tErrors('save_kri_failed'));
        }
        const ownerId = kri.id;
        try {
            const result = await kriApi.updateKRI(ownerId, {
                ...data,
                linked_vendor_ids: vendorIds,
            });
            if (detailOwnerRef.current !== ownerId) {
                return { kind: 'updated' };
            }
            const parsed = parseUpdateResult(result);
            if (parsed.kind === 'approval') {
                announceApprovalQueued({ approvalId: parsed.approvalId });
                return parsed;
            }

            if (detailOwnerRef.current === ownerId) {
                await fetchKRI();
            }
            return { kind: 'updated' };
        } catch (error) {
            if (detailOwnerRef.current !== ownerId) {
                return { kind: 'updated' };
            }
            if (error instanceof ApiClientError || error instanceof Error) {
                throw error;
            }
            throw new Error(tErrors('save_kri_failed'), { cause: error });
        }
    }, [announceApprovalQueued, fetchKRI, kri, tErrors]);

    const handleRecordSuccess = useCallback(() => {
        if (kri && detailOwnerRef.current === kri.id) {
            void fetchKRI();
            void fetchHistory(kri.id);
        }
    }, [fetchHistory, fetchKRI, kri]);

    const dueDate = kri?.required_due_date ? new Date(kri.required_due_date) : null;
    const isOverdue = (kri?.days_overdue ?? 0) > 0;
    const hasKriCapabilities = Boolean(kri?.capabilities && 'can_request_history_correction' in kri.capabilities);
    const hasHistoryCapabilities = Boolean(historyCapabilities && 'can_request_correction' in historyCapabilities);
    const kriCanCorrect = resolveCapabilityFlag(
        kri?.capabilities,
        'can_request_history_correction',
    );
    const historyCanCorrect = resolveCapabilityFlag(
        historyCapabilities,
        'can_request_correction',
    );
    const canRequestHistoryCorrection = Boolean(kri && !kri.is_archived) && (
        hasKriCapabilities && hasHistoryCapabilities
            ? kriCanCorrect && historyCanCorrect
            : kriCanCorrect || historyCanCorrect
    );
    const canRecordValue = resolveCapabilityFlag(
        kri?.capabilities,
        'can_submit_value',
    );

    return {
        activeTab,
        canRecordValue,
        canRequestHistoryCorrection,
        deleteErrorKey,
        dueDate,
        handleDelete,
        handleRecordSuccess,
        restoreState,
        handleSave,
        history,
        historyOutcome,
        historyAccessDenied: historySnapshot.isCurrentQuery && historyOutcome.kind === 'denied' && historyAccessDenied,
        historyPage,
        setHistoryPage,
        historyTotal,
        isDeleteDialogOpen,
        isDeleting,
        isEditModalOpen,
        isIssueModalOpen,
        isRetrying,
        isLoadingHistory,
        isOverdue,
        isValueModalOpen,
        kri,
        kriId,
        linkedRisk,
        linkedRiskOutcome,
        loadOutcome,
        refreshKri: fetchKRI,
        refreshHistory: fetchHistory,
        retryLinkedRisk: () => kri && fetchLinkedRisk(kri.id, kri.risk_id),
        selectedHistoryEntry,
        setActiveTab,
        setDeleteErrorKey,
        setIsDeleteDialogOpen,
        setIsEditModalOpen,
        setIsIssueModalOpen,
        setIsValueModalOpen,
        setSelectedHistoryEntry,
    };
}
