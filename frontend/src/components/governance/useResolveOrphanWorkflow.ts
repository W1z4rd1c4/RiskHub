import { reasonField } from '@/services/api/governedReason';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { apiClient, ApiClientError } from '@/services/apiClient';
import { controlApi } from '@/services/controlApi';
import { departmentApi } from '@/services/departmentApi';
import { lookupApi } from '@/services/lookupApi';
import { logError } from '@/services/logger';
import { orphanedItemsApi } from '@/services/orphanedItemsApi';
import { riskApi } from '@/services/riskApi';
import { userApi } from '@/services/userApi';
import { isApprovalCreatedResponse, type ApprovalCreatedResponse } from '@/types/approval';
import type { ControlRiskLink } from '@/types/control';
import type { OrphanedItem, ResolveOrphanRequest } from '@/types/orphanedItem';
import type { RiskSummary } from '@/types/risk';

import { buildOrphanResolutionLabel, resolveOrphanStaleTarget } from './orphanResolutionState';
import {
    canSubmitOrphanResolution,
    filterRisks,
    getOrphanResolutionRequirements,
    sortedAssignableUsers,
    toActiveUserOptions,
    uniqueRiskDepartments,
    type OrphanUserOption,
    type OrphanDepartmentOption,
    type OrphanUserRead,
} from './resolveOrphanHelpers';

interface UseResolveOrphanWorkflowOptions {
    isOpen: boolean;
    onClose: () => void;
    onApprovalQueued?: (response: ApprovalCreatedResponse) => void;
    onResolved: () => void;
    orphan: OrphanedItem | null;
}

function ownerLookupFailureMessage(itemType: OrphanedItem['item_type'] | undefined): string {
    let entityName = 'Process';
    if (itemType === 'asset') {
        entityName = 'Asset';
    } else if (itemType === 'vendor') {
        entityName = 'Vendor';
    } else if (itemType === 'threat') {
        entityName = 'Threat Steward';
    }
    return `Failed to search ${entityName} owners:`;
}

export function useResolveOrphanWorkflow({
    isOpen,
    onClose,
    onApprovalQueued,
    onResolved,
    orphan,
}: UseResolveOrphanWorkflowOptions) {
    const [users, setUsers] = useState<OrphanUserOption[]>([]);
    const [selectedUserId, setSelectedUserId] = useState<number | null>(null);
    const [selectedDepartmentId, setSelectedDepartmentId] = useState<number | null>(null);
    const [selectedRiskId, setSelectedRiskId] = useState<number | null>(null);
    const [allDepartments, setAllDepartments] = useState<OrphanDepartmentOption[]>([]);
    const [allRisks, setAllRisks] = useState<RiskSummary[]>([]);
    const [linkedRisks, setLinkedRisks] = useState<ControlRiskLink[]>([]);
    const [isSubmitting, setIsSubmitting] = useState(false);
    const [errorKey, setErrorKey] = useState<string | null>(null);
    const [searchQuery, setSearchQuery] = useState('');
    const [departmentSearchQuery, setDepartmentSearchQuery] = useState('');
    const [riskSearchQuery, setRiskSearchQuery] = useState('');
    const [selectedDeptFilter, setSelectedDeptFilter] = useState<string | null>(null);
    const [isInitialized, setIsInitialized] = useState(false);
    const [initFailed, setInitFailed] = useState(false);
    const [selectedRiskDept, setSelectedRiskDept] = useState('');
    const [requestReason, setRequestReason] = useState('');
    const [requestReasonInvalid, setRequestReasonInvalid] = useState(false);
    const [reasonRequiredOverride, setReasonRequiredOverride] = useState(false);
    const requestReasonRequired = orphan?.request_reason_required === true
        || reasonRequiredOverride;
    const requestReasonRef = useRef<HTMLTextAreaElement | null>(null);
    const initTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    const ownerSearchTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    const ownerRequestRef = useRef(0);
    const departmentSearchTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    const departmentRequestRef = useRef(0);
    const lastLoadedOwnerQueryRef = useRef<string | null>(null);
    const lastLoadedDeptQueryRef = useRef<string | null>(null);
    const modalGenerationRef = useRef(0);

    // A server-side policy change can mount the reason control for the first time.
    useEffect(() => {
        if (isOpen && requestReasonRequired && requestReasonInvalid && !isSubmitting) {
            requestReasonRef.current?.focus();
        }
    }, [isOpen, isSubmitting, requestReasonInvalid, requestReasonRequired]);

    // Primitive keys so the loaders' memoization tracks exactly what they read.
    const orphanItemType = orphan?.item_type;
    const orphanItemId = orphan?.item_id;

    const clearInitTimer = useCallback(() => {
        if (initTimerRef.current) {
            clearTimeout(initTimerRef.current);
            initTimerRef.current = null;
        }
    }, []);

    const fetchControlStatus = useCallback(async (generation = modalGenerationRef.current) => {
        if (orphanItemType === 'control' && orphanItemId !== undefined) {
            const risks = await controlApi.getLinkedRisks(orphanItemId);
            if (generation === modalGenerationRef.current) {
                setLinkedRisks(risks);
            }
        }
    }, [orphanItemId, orphanItemType]);

    const loadDepartments = useCallback(async (query?: string, generation = modalGenerationRef.current) => {
        if (orphanItemType === 'vendor' || orphanItemType === 'threat') {
            if (generation === modalGenerationRef.current) setAllDepartments([]);
            return;
        }
        if (orphanItemType === 'process' || orphanItemType === 'asset') {
            const requestId = ++departmentRequestRef.current;
            const params = {
                limit: 50,
                q: query?.trim() || undefined,
            };
            const departments = orphanItemType === 'asset'
                ? await lookupApi.getAssetDepartments(params)
                : await lookupApi.getProcessDepartments(params);
            if (generation === modalGenerationRef.current && requestId === departmentRequestRef.current) {
                setAllDepartments(departments);
            }
            return;
        }
        const departments = await departmentApi.getDepartments();
        if (generation === modalGenerationRef.current) setAllDepartments(departments);
    }, [orphanItemType]);

    const loadRisks = useCallback(async (generation = modalGenerationRef.current) => {
        const response = await riskApi.getRisks({ limit: 100 });
        if (generation === modalGenerationRef.current) {
            setAllRisks(response.items);
        }
    }, []);

    const loadUsers = useCallback(async (query?: string, generation = modalGenerationRef.current) => {
        if (orphanItemType === 'threat') {
            const requestId = ++ownerRequestRef.current;
            const stewards = await lookupApi.getThreatStewards({
                limit: 50,
                q: query?.trim() || undefined,
            });
            if (generation === modalGenerationRef.current && requestId === ownerRequestRef.current) {
                setUsers(stewards.map((user) => ({
                    id: user.id,
                    name: user.name,
                    email: user.email,
                    department_id: null,
                    role_name: 'ciso',
                })));
            }
            return;
        }
        if (orphanItemType === 'process' || orphanItemType === 'asset' || orphanItemType === 'vendor') {
            const requestId = ++ownerRequestRef.current;
            const params = { limit: 50, q: query?.trim() || undefined };
            let owners;
            if (orphanItemType === 'asset') {
                owners = await lookupApi.getAssetOwners(params);
            } else if (orphanItemType === 'vendor') {
                owners = await lookupApi.getVendorOwners(params);
            } else {
                owners = await lookupApi.getProcessOwners(params);
            }
            if (generation === modalGenerationRef.current && requestId === ownerRequestRef.current) {
                setUsers(owners.map((user) => ({
                    id: user.id,
                    name: user.name,
                    email: user.email,
                    department_id: user.department_id ?? null,
                    department_name: user.department_name ?? undefined,
                    role_name: user.role_name ?? undefined,
                })));
            }
            return;
        }
        const activeUsers = (await userApi.listUsers(0, 100)) as OrphanUserRead[];
        if (generation === modalGenerationRef.current) setUsers(toActiveUserOptions(activeUsers));
    }, [orphanItemType]);

    useEffect(() => {
        if (!isOpen || !isInitialized || initFailed || !['process', 'asset', 'vendor', 'threat'].includes(orphan?.item_type ?? '')) return;
        if (lastLoadedOwnerQueryRef.current === searchQuery) return;
        const generation = modalGenerationRef.current;
        if (ownerSearchTimerRef.current) clearTimeout(ownerSearchTimerRef.current);
        ownerSearchTimerRef.current = setTimeout(() => {
            if (generation !== modalGenerationRef.current) return;
            lastLoadedOwnerQueryRef.current = searchQuery;
            void loadUsers(searchQuery, generation).catch((err) => {
                if (generation !== modalGenerationRef.current) return;
                logError(ownerLookupFailureMessage(orphan?.item_type), err);
                setErrorKey(apiClient.toUiMessageKey(err));
            });
        }, 200);
        return () => {
            if (ownerSearchTimerRef.current) clearTimeout(ownerSearchTimerRef.current);
        };
    }, [initFailed, isInitialized, isOpen, loadUsers, orphan?.item_type, searchQuery]);

    useEffect(() => {
        if (!isOpen || !isInitialized || initFailed || (orphan?.item_type !== 'process' && orphan?.item_type !== 'asset')) return;
        if (lastLoadedDeptQueryRef.current === departmentSearchQuery) return;
        const generation = modalGenerationRef.current;
        if (departmentSearchTimerRef.current) clearTimeout(departmentSearchTimerRef.current);
        departmentSearchTimerRef.current = setTimeout(() => {
            if (generation !== modalGenerationRef.current) return;
            lastLoadedDeptQueryRef.current = departmentSearchQuery;
            void loadDepartments(departmentSearchQuery, generation).catch((err) => {
                if (generation !== modalGenerationRef.current) return;
                logError('Failed to search Process departments:', err);
                setErrorKey(apiClient.toUiMessageKey(err));
            });
        }, 200);
        return () => {
            if (departmentSearchTimerRef.current) clearTimeout(departmentSearchTimerRef.current);
        };
    }, [departmentSearchQuery, initFailed, isInitialized, isOpen, loadDepartments, orphan?.item_type]);

    const initializeData = useCallback(async (generation: number) => {
        try {
            const promises: Promise<unknown>[] = [
                loadUsers(undefined, generation),
                loadDepartments(undefined, generation),
            ];

            if (orphanItemType === 'control' || orphanItemType === 'kri') {
                promises.push(loadRisks(generation));
            }

            if (orphanItemType === 'control') {
                promises.push(fetchControlStatus(generation));
            }

            await Promise.all(promises);
            if (generation !== modalGenerationRef.current) return;
            lastLoadedOwnerQueryRef.current = '';
            lastLoadedDeptQueryRef.current = '';
            clearInitTimer();
            initTimerRef.current = setTimeout(() => {
                if (generation === modalGenerationRef.current) {
                    setInitFailed(false);
                    setIsInitialized(true);
                }
            }, 150);
        } catch (err) {
            if (generation !== modalGenerationRef.current) return;
            logError('Failed to initialize resolution data:', err);
            clearInitTimer();
            setErrorKey(apiClient.toUiMessageKey(err));
            setInitFailed(true);
            setIsInitialized(true);
        }
    }, [clearInitTimer, fetchControlStatus, loadDepartments, loadRisks, loadUsers, orphanItemType]);

    const retryInit = useCallback(() => {
        if (!isOpen || !orphan) return;
        const generation = ++modalGenerationRef.current;
        clearInitTimer();
        lastLoadedOwnerQueryRef.current = null;
        lastLoadedDeptQueryRef.current = null;
        setIsInitialized(false);
        setInitFailed(false);
        setErrorKey(null);
        void initializeData(generation);
    }, [clearInitTimer, initializeData, isOpen, orphan]);

    useEffect(() => {
        const generation = ++modalGenerationRef.current;
        if (!isOpen) {
            clearInitTimer();
            return () => {
                if (modalGenerationRef.current === generation) modalGenerationRef.current += 1;
            };
        }

        lastLoadedOwnerQueryRef.current = null;
        lastLoadedDeptQueryRef.current = null;
        setIsInitialized(false);
        setInitFailed(false);
        setLinkedRisks([]);
        setSelectedUserId(null);
        setSelectedDepartmentId(null);
        setSelectedRiskId(null);
        setErrorKey(null);
        setSearchQuery('');
        setDepartmentSearchQuery('');
        setRiskSearchQuery('');
        setSelectedDeptFilter(null);
        setSelectedRiskDept('');
        setRequestReason('');
        setRequestReasonInvalid(false);
        setReasonRequiredOverride(false);

        if (orphan) {
            void initializeData(generation);
        }

        return () => {
            if (modalGenerationRef.current === generation) modalGenerationRef.current += 1;
            clearInitTimer();
        };
    }, [clearInitTimer, initializeData, isOpen, orphan]);

    const requirements = useMemo(() => {
        return orphan ? getOrphanResolutionRequirements(orphan, linkedRisks, isInitialized) : null;
    }, [isInitialized, linkedRisks, orphan]);

    const uniqueDepartments = useMemo(() => uniqueRiskDepartments(allRisks), [allRisks]);

    const filteredRisks = useMemo(() => {
        return filterRisks(allRisks, riskSearchQuery, selectedRiskDept);
    }, [allRisks, riskSearchQuery, selectedRiskDept]);

    const sortedUsers = useMemo(() => {
        return sortedAssignableUsers(users, searchQuery, selectedDeptFilter, orphan?.department_name ?? null);
    }, [orphan?.department_name, searchQuery, selectedDeptFilter, users]);

    const staleTarget = resolveOrphanStaleTarget({ stale: errorKey === 'orphaned_items.errors.stale_target' });
    const safeOrphanLabel = buildOrphanResolutionLabel(orphan?.item_name, orphan?.item_type ?? 'item');
    const canSubmit = orphan && requirements && !initFailed
        ? canSubmitOrphanResolution({
            isInitialized,
            isSubmitting,
            orphan,
            requirements,
            selectedDepartmentId,
            selectedRiskId,
            selectedUserId,
        }) && staleTarget.canSubmit
        : false;

    const isKriReportingOwnerOrphan = orphan?.item_type === 'kri' && !requirements?.requiresRisk;

    function handleSelectUser(user: OrphanUserOption) {
        setSelectedUserId(user.id);
        if (orphan?.item_type !== 'vendor' && !isKriReportingOwnerOrphan) {
            setSelectedDepartmentId((current) => (
                orphan?.item_type === 'process' || orphan?.item_type === 'asset' ? current ?? user.department_id : user.department_id
            ));
        }
    }

    function handleRequestReasonChange(value: string) {
        setRequestReason(value);
        if (value.trim()) setRequestReasonInvalid(false);
    }

    async function handleSubmit() {
        if (!orphan) {
            return;
        }
        if (requestReasonRequired && !requestReason.trim()) {
            setRequestReasonInvalid(true);
            requestReasonRef.current?.focus();
            return;
        }
        setIsSubmitting(true);
        setErrorKey(null);

        try {
            const request: ResolveOrphanRequest = {
                new_owner_id: selectedUserId || undefined,
                department_id: orphan.item_type === 'threat'
                    || orphan.item_type === 'vendor'
                    || isKriReportingOwnerOrphan
                    ? undefined
                    : selectedDepartmentId || undefined,
                target_risk_id: isKriReportingOwnerOrphan ? undefined : selectedRiskId || undefined,
            };
            if (requestReasonRequired) {
                Object.assign(request, reasonField(requestReason));
            }
            const response = await orphanedItemsApi.resolveOrphan(orphan.id, request);
            if (isApprovalCreatedResponse(response)) {
                onApprovalQueued?.(response);
                return;
            }
            onResolved();
            onClose();
        } catch (err: unknown) {
            logError('Failed to resolve orphan:', err);
            if (
                err instanceof ApiClientError
                && err.status === 422
                && err.code === 'governed_mutation_reason_required'
            ) {
                setReasonRequiredOverride(true);
                setRequestReasonInvalid(true);
                setErrorKey(null);
            } else {
                setErrorKey(apiClient.toUiMessageKey(err));
            }
        } finally {
            setIsSubmitting(false);
        }
    }

    return {
        allDepartments,
        canSubmit,
        departmentSearchQuery,
        errorKey,
        filteredRisks,
        handleSelectUser,
        handleRequestReasonChange,
        handleSubmit,
        initFailed,
        isInitialized,
        isSubmitting,
        requirements,
        requestReason,
        requestReasonInvalid,
        requestReasonRef,
        requestReasonRequired,
        retryInit,
        riskSearchQuery,
        safeOrphanLabel,
        searchQuery,
        selectedDepartmentId,
        selectedDeptFilter,
        selectedRiskDept,
        selectedRiskId,
        selectedUserId,
        setRiskSearchQuery,
        setSearchQuery,
        setDepartmentSearchQuery,
        setSelectedDepartmentId,
        setSelectedDeptFilter,
        setSelectedRiskDept,
        setSelectedRiskId,
        sortedUsers,
        uniqueDepartments,
    };
}
