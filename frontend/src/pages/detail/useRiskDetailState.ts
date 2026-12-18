import { executeGovernedMutation, type LinkMutationContinuation } from '@/lib/governedMutationOutcome';
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';

import { approvalIdFromResponse, useApprovalQueued } from '@/hooks/useApprovalQueued';
import { useContentTabQuery } from '@/hooks/useContentTabQuery';
import { useFeedback } from '@/hooks/useFeedback';
import { translateUiMessage, useFormat, useTranslation } from '@/i18n/hooks';
import { invalidateCommitteeQueries } from '@/lib/queryClient';
import type { DetailActionMessage } from '@/pages/detail/DetailActionBanner';
import { useEntityDetailMutationWorkflow } from '@/pages/detail/useEntityDetailMutationWorkflow';
import { useDetailQuery } from '@/pages/detail/useDetailQuery';
import { useCollectionDataState } from '@/pages/shared/collectionPageState';
import { apiClient, isSingleRecordUnavailableError } from '@/services/apiClient';
import { isAbortError } from '@/services/api/requestRuntime';
import { kriApi } from '@/services/kriApi';
import { logError } from '@/services/logger';
import { riskApi } from '@/services/riskApi';
import type { HistoryTimelineItem } from '@/types/history';
import type { OverdueKRI } from '@/types/kri';
import type { ControlEffectiveness, Risk, RiskControlLink } from '@/types/risk';
import type { Vendor } from '@/types/vendor';

import { buildRiskKriHistoryItems } from './riskDetailHistory';

export type RiskDetailTabView = 'overview' | 'history' | 'assessment';
export type RiskLinkDialogMode = 'both' | 'search-only' | 'links-only';
export const riskDetailTabs = ['overview', 'history', 'assessment'] as const;

interface UseRiskDetailStateArgs {
    rawId: string | undefined;
    returnTo: string;
}

function collectionPayload<T>(items: T[]) {
    return { items, groups: [], capabilities: null, total: items.length };
}

const sidecarFailureOptions = {
    fallbackErrorKey: 'errorKeys.unexpected',
    toErrorKey: (error: unknown) => apiClient.toUiMessageKey(error),
};

const protectedSidecarFailureOptions = {
    ...sidecarFailureOptions,
    isAccessDenied: isSingleRecordUnavailableError,
};

export function useRiskDetailState({ rawId, returnTo }: UseRiskDetailStateArgs) {
    const navigate = useNavigate();
    const queryClient = useQueryClient();
    const { t } = useTranslation('common');
    const format = useFormat();
    const feedback = useFeedback();
    const announceApprovalQueued = useApprovalQueued();
    const [activeTab, setActiveTab] = useContentTabQuery<RiskDetailTabView>({
        tabs: riskDetailTabs,
        defaultTab: 'overview',
    });
    const [approvalMessage, setApprovalMessage] = useState<DetailActionMessage | null>(null);
    const [dialogMode, setDialogMode] = useState<RiskLinkDialogMode>('both');
    const [isCreateDialogOpen, setIsCreateDialogOpen] = useState(false);
    const [isDeleteDialogOpen, setIsDeleteDialogOpen] = useState(false);
    const [isIssueModalOpen, setIsIssueModalOpen] = useState(false);
    const [isLinkDialogOpen, setIsLinkDialogOpen] = useState(false);
    const [linkErrorKey, setLinkErrorKey] = useState<string | null>(null);
    const {
        applyFailure: applyLinkedControlsFailure,
        applySuccess: applyLinkedControlsSuccess,
        beginQuery: beginLinkedControlsQuery,
        items: linkedControls,
        outcome: linkedControlsOutcome,
        reset: resetLinkedControls,
        setIsLoading: setLinkedControlsLoading,
    } = useCollectionDataState<RiskControlLink>();
    const {
        applyFailure: applyLinkedVendorsFailure,
        applySuccess: applyLinkedVendorsSuccess,
        beginQuery: beginLinkedVendorsQuery,
        items: linkedVendors,
        outcome: linkedVendorsOutcome,
        reset: resetLinkedVendors,
        setIsLoading: setLinkedVendorsLoading,
    } = useCollectionDataState<Vendor>();
    const {
        applyFailure: applyOverdueKrisFailure,
        applySuccess: applyOverdueKrisSuccess,
        beginQuery: beginOverdueKrisQuery,
        items: overdueKRIs,
        outcome: overdueKrisOutcome,
        reset: resetOverdueKris,
        setIsLoading: setOverdueKrisLoading,
    } = useCollectionDataState<OverdueKRI>();
    const {
        applyFailure: applyKriHistoryFailure,
        applySuccess: applyKriHistorySuccess,
        beginQuery: beginKriHistoryQuery,
        items: kriHistoryItems,
        outcome: kriHistoryOutcome,
        reset: resetKriHistory,
        setIsLoading: setKriHistoryLoading,
    } = useCollectionDataState<HistoryTimelineItem>();
    const controllersRef = useRef<Record<string, AbortController | undefined>>({});
    const loadRisk = useCallback(
        (riskId: number, signal?: AbortSignal) => riskApi.getRisk(riskId, { signal }),
        [],
    );

    const {
        isRetrying,
        loadOutcome,
        refetch,
        resource: risk,
        resourceId,
    } = useDetailQuery<Risk>({ entity: 'risk', rawId, load: loadRisk });
    const detailOwnerRef = useRef(resourceId);
    useLayoutEffect(() => {
        detailOwnerRef.current = resourceId;
    }, [resourceId]);

    useEffect(() => () => {
        detailOwnerRef.current = null;
        Object.values(controllersRef.current).forEach((controller) => controller?.abort());
    }, []);

    const replaceController = useCallback((lane: string) => {
        controllersRef.current[lane]?.abort();
        const controller = new AbortController();
        controllersRef.current[lane] = controller;
        return controller;
    }, []);

    const fetchLinkedControls = useCallback(async (ownerId: number) => {
        const queryIdentity = String(ownerId);
        const controller = replaceController('controls');
        beginLinkedControlsQuery(queryIdentity);
        setLinkedControlsLoading(true);
        try {
            const items = await riskApi.getLinkedControls(ownerId, { signal: controller.signal });
            if (controller.signal.aborted || detailOwnerRef.current !== ownerId) return;
            applyLinkedControlsSuccess(queryIdentity, collectionPayload(items));
        } catch (error) {
            if (isAbortError(error) || controller.signal.aborted || detailOwnerRef.current !== ownerId) return;
            applyLinkedControlsFailure(error, protectedSidecarFailureOptions);
        } finally {
            if (detailOwnerRef.current === ownerId && !controller.signal.aborted) {
                setLinkedControlsLoading(false);
            }
        }
    }, [
        applyLinkedControlsFailure,
        applyLinkedControlsSuccess,
        beginLinkedControlsQuery,
        replaceController,
        setLinkedControlsLoading,
    ]);

    const fetchLinkedVendors = useCallback(async (ownerId: number) => {
        const queryIdentity = String(ownerId);
        const controller = replaceController('vendors');
        beginLinkedVendorsQuery(queryIdentity);
        setLinkedVendorsLoading(true);
        try {
            const items = await riskApi.getLinkedVendors(ownerId, { signal: controller.signal });
            if (controller.signal.aborted || detailOwnerRef.current !== ownerId) return;
            applyLinkedVendorsSuccess(queryIdentity, collectionPayload(items));
        } catch (error) {
            if (isAbortError(error) || controller.signal.aborted || detailOwnerRef.current !== ownerId) return;
            applyLinkedVendorsFailure(error, protectedSidecarFailureOptions);
        } finally {
            if (detailOwnerRef.current === ownerId && !controller.signal.aborted) {
                setLinkedVendorsLoading(false);
            }
        }
    }, [
        applyLinkedVendorsFailure,
        applyLinkedVendorsSuccess,
        beginLinkedVendorsQuery,
        replaceController,
        setLinkedVendorsLoading,
    ]);

    const fetchOverdueKris = useCallback(async (ownerId: number, departmentId: number | null) => {
        const queryIdentity = String(ownerId);
        const controller = replaceController('overdue-kris');
        beginOverdueKrisQuery(queryIdentity);
        setOverdueKrisLoading(true);
        try {
            const items = await kriApi.getOverdue(
                departmentId !== null ? { department_id: departmentId } : undefined,
                { signal: controller.signal },
            );
            if (controller.signal.aborted || detailOwnerRef.current !== ownerId) return;
            applyOverdueKrisSuccess(queryIdentity, collectionPayload(items));
        } catch (error) {
            if (isAbortError(error) || controller.signal.aborted || detailOwnerRef.current !== ownerId) return;
            applyOverdueKrisFailure(error, sidecarFailureOptions);
        } finally {
            if (detailOwnerRef.current === ownerId && !controller.signal.aborted) {
                setOverdueKrisLoading(false);
            }
        }
    }, [
        applyOverdueKrisFailure,
        applyOverdueKrisSuccess,
        beginOverdueKrisQuery,
        replaceController,
        setOverdueKrisLoading,
    ]);

    const fetchKriHistory = useCallback(async (
        ownerId: number,
        kris: NonNullable<Risk['kris']>,
    ) => {
        const queryIdentity = String(ownerId);
        const controller = replaceController('kri-history');
        beginKriHistoryQuery(queryIdentity);
        setKriHistoryLoading(true);
        if (kris.length === 0) {
            applyKriHistorySuccess(queryIdentity, collectionPayload([]));
            setKriHistoryLoading(false);
            return;
        }
        try {
            const results = await Promise.all(
                kris.map((kri) => kriApi.getHistory(
                    kri.id,
                    { size: 50 },
                    { signal: controller.signal },
                ).then((response) => ({ kri, items: response.items }))),
            );
            if (controller.signal.aborted || detailOwnerRef.current !== ownerId) return;
            const items = buildRiskKriHistoryItems(results, {
                language: format.locale,
                recordedByLabel: t('risks:history.recorded_by'),
                systemLabel: t('risks:history.system'),
            });
            applyKriHistorySuccess(queryIdentity, collectionPayload(items));
        } catch (error) {
            if (isAbortError(error) || controller.signal.aborted || detailOwnerRef.current !== ownerId) return;
            logError('Failed to fetch KRI history.', error);
            applyKriHistoryFailure(error, protectedSidecarFailureOptions);
        } finally {
            if (detailOwnerRef.current === ownerId && !controller.signal.aborted) {
                setKriHistoryLoading(false);
            }
        }
    }, [
        format.locale,
        applyKriHistoryFailure,
        applyKriHistorySuccess,
        beginKriHistoryQuery,
        replaceController,
        setKriHistoryLoading,
        t,
    ]);

    // D9 / D12: direct outcomes are toasts; an approval-routed archive keeps the
    // user on the risk with the pending notice. Failures stay in the banner.
    const { isMutating: isDeleting, runEntityMutation } = useEntityDetailMutationWorkflow({
        onApprovalQueued: (response) => announceApprovalQueued({ approvalId: approvalIdFromResponse(response) }),
        onSuccessMessage: (message) => feedback.success({ title: translateUiMessage(t, message.key) }),
        setMessage: setApprovalMessage,
        toErrorKey: (error) => apiClient.toUiMessageKey(error),
    });

    const riskLoadedId = risk?.id ?? null;
    const riskDepartmentId = risk?.department_id ?? risk?.department?.id ?? null;
    const hasKris = (risk?.kris?.length ?? 0) > 0;
    const riskKrisRef = useRef(risk?.kris ?? []);
    useLayoutEffect(() => {
        riskKrisRef.current = risk?.kris ?? [];
    }, [risk?.kris]);
    const kriIdsKey = (risk?.kris ?? []).map((kri) => kri.id).join(',');

    const sidecarsStartedForRef = useRef<number | null>(null);

    useEffect(() => {
        Object.values(controllersRef.current).forEach((controller) => controller?.abort());
        controllersRef.current = {};
        sidecarsStartedForRef.current = null;
        resetLinkedControls();
        resetLinkedVendors();
        resetOverdueKris();
        resetKriHistory();
        setApprovalMessage(null);
        setDialogMode('both');
        setIsCreateDialogOpen(false);
        setIsDeleteDialogOpen(false);
        setIsIssueModalOpen(false);
        setIsLinkDialogOpen(false);
        setLinkErrorKey(null);
    }, [
        resetKriHistory,
        resetLinkedControls,
        resetLinkedVendors,
        resetOverdueKris,
        resourceId,
    ]);

    useEffect(() => {
        if (resourceId === null) return;
        if (loadOutcome === 'unavailable') {
            Object.values(controllersRef.current).forEach((controller) => controller?.abort());
            controllersRef.current = {};
            sidecarsStartedForRef.current = null;
            resetLinkedControls();
            resetLinkedVendors();
            resetOverdueKris();
            resetKriHistory();
            return;
        }
        if (sidecarsStartedForRef.current !== resourceId) {
            sidecarsStartedForRef.current = resourceId;
            void fetchLinkedControls(resourceId);
            void fetchLinkedVendors(resourceId);
        }
    }, [
        fetchLinkedControls,
        fetchLinkedVendors,
        loadOutcome,
        resetKriHistory,
        resetLinkedControls,
        resetLinkedVendors,
        resetOverdueKris,
        resourceId,
    ]);

    useEffect(() => {
        if (riskLoadedId === null || riskLoadedId !== resourceId) return;
        if (!hasKris) {
            controllersRef.current['overdue-kris']?.abort();
            applyOverdueKrisSuccess(String(riskLoadedId), collectionPayload([]));
            setOverdueKrisLoading(false);
            return;
        }
        void fetchOverdueKris(riskLoadedId, riskDepartmentId);
    }, [
        applyOverdueKrisSuccess,
        fetchOverdueKris,
        hasKris,
        resourceId,
        riskDepartmentId,
        riskLoadedId,
        setOverdueKrisLoading,
    ]);

    useEffect(() => {
        if (activeTab === 'history' && riskLoadedId !== null && riskLoadedId === resourceId) {
            void fetchKriHistory(riskLoadedId, riskKrisRef.current);
        }
    }, [activeTab, fetchKriHistory, kriIdsKey, resourceId, riskLoadedId]);

    const refreshData = useCallback(async () => {
        const ownerId = detailOwnerRef.current;
        if (ownerId === null) return;
        if (loadOutcome === 'unavailable') {
            await refetch();
            return;
        }
        await Promise.all([
            refetch(),
            fetchLinkedControls(ownerId),
            fetchLinkedVendors(ownerId),
            ...(hasKris ? [fetchOverdueKris(ownerId, riskDepartmentId)] : []),
            ...(activeTab === 'history' && riskLoadedId === ownerId && hasKris
                ? [fetchKriHistory(ownerId, riskKrisRef.current)]
                : []),
        ]);
    }, [
        activeTab,
        fetchKriHistory,
        fetchLinkedControls,
        fetchLinkedVendors,
        fetchOverdueKris,
        hasKris,
        loadOutcome,
        refetch,
        riskDepartmentId,
        riskLoadedId,
    ]);

    const handleArchive = useCallback(async (reason?: string) => {
        if (!risk) return;
        const outcome = await runEntityMutation({
            execute: () => riskApi.deleteRisk(risk.id, reason || 'Archived by user'),
            approvalKey: 'risks:messages.archive_submitted_for_approval',
            isCurrent: () => detailOwnerRef.current === risk.id,
            onDirectSuccess: () => {
                void invalidateCommitteeQueries(queryClient);
                feedback.success({ title: t('outcome.archived', { name: risk.name }) });
                void navigate(returnTo);
            },
        });
        if (
            detailOwnerRef.current === risk.id
            && (outcome.kind === 'approval_queued' || outcome.kind === 'direct_success')
        ) {
            setIsDeleteDialogOpen(false);
        }
    }, [feedback, navigate, queryClient, returnTo, risk, runEntityMutation, t]);

    const handleRestore = useCallback(async () => {
        if (!risk) return;
        const ownerId = risk.id;
        await runEntityMutation({
            execute: () => riskApi.restoreRisk(ownerId),
            successKey: 'risks:messages.restore_success',
            isCurrent: () => detailOwnerRef.current === ownerId,
            onDirectSuccess: async () => {
                void invalidateCommitteeQueries(queryClient);
                if (detailOwnerRef.current === ownerId) await refreshData();
            },
        });
    }, [queryClient, refreshData, risk, runEntityMutation]);

    const handleLinkControl = useCallback(async (
        controlId: number,
        effectiveness: ControlEffectiveness,
        notes?: string,
    ): Promise<LinkMutationContinuation> => {
        if (!risk) return;
        const ownerId = risk.id;
        const isCurrent = () => detailOwnerRef.current === ownerId;
        setLinkErrorKey(null);
        try {
            const outcome = await executeGovernedMutation(
                () => riskApi.linkControl(ownerId, { control_id: controlId, effectiveness, notes }), isCurrent,
            );
            if (outcome.kind === 'superseded') return outcome;
            if (outcome.kind === 'pending') {
                announceApprovalQueued({ approvalId: outcome.approvalId });
                return outcome;
            }
            await fetchLinkedControls(ownerId);
            return isCurrent() ? outcome : { kind: 'superseded' };
        } catch (error) {
            if (!isCurrent()) return { kind: 'superseded' };
            logError('Linking failed.', error);
            setLinkErrorKey(apiClient.toUiMessageKey(error));
            throw error;
        }
    }, [announceApprovalQueued, fetchLinkedControls, risk]);

    const handleUnlinkControl = useCallback(async (controlId: number): Promise<LinkMutationContinuation> => {
        if (!risk) return;
        const ownerId = risk.id;
        const isCurrent = () => detailOwnerRef.current === ownerId;
        setLinkErrorKey(null);
        const outcome = await executeGovernedMutation(() => riskApi.unlinkControl(ownerId, controlId), isCurrent);
        if (outcome.kind === 'superseded') return outcome;
        if (outcome.kind === 'pending') {
            announceApprovalQueued({ approvalId: outcome.approvalId });
            return outcome;
        }
        // Current failure remains a rejection for the open unlink confirmation.
        await fetchLinkedControls(ownerId);
        return isCurrent() ? outcome : { kind: 'superseded' };
    }, [announceApprovalQueued, fetchLinkedControls, risk]);

    return {
        activeTab,
        approvalMessage,
        dialogMode,
        handleArchive,
        handleLinkControl,
        handleRestore,
        handleUnlinkControl,
        isCreateDialogOpen,
        isDeleteDialogOpen,
        isDeleting,
        isIssueModalOpen,
        isLinkDialogOpen,
        isRetrying,
        kriHistoryItems,
        kriHistoryOutcome,
        linkErrorKey,
        linkedControls,
        linkedControlsOutcome,
        linkedVendors,
        linkedVendorsOutcome,
        loadOutcome,
        overdueKRIs,
        overdueKrisOutcome,
        refreshData,
        resourceId,
        retryKriHistory: () => risk && fetchKriHistory(risk.id, risk.kris ?? []),
        retryLinkedControls: () => risk && fetchLinkedControls(risk.id),
        retryLinkedVendors: () => risk && fetchLinkedVendors(risk.id),
        retryOverdueKris: () => risk && fetchOverdueKris(risk.id, riskDepartmentId),
        risk,
        setActiveTab,
        setApprovalMessage,
        setDialogMode,
        setIsCreateDialogOpen,
        setIsDeleteDialogOpen,
        setIsIssueModalOpen,
        setIsLinkDialogOpen,
        setLinkErrorKey,
    };
}
