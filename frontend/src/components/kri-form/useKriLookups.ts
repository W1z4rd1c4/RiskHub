import { useEffect, useMemo, useRef, useState } from 'react';

import type { KRIVendorOption } from '@/components/kri/KRIVendorSelector';
import { isAbortError } from '@/services/api/requestRuntime';
import { lookupApi } from '@/services/lookupApi';
import { riskApi } from '@/services/riskApi';
import { vendorApi } from '@/services/vendorApi';
import { vendorLinkApi } from '@/services/vendorLinkApi';
import type { RiskSummary } from '@/types/risk';

import type { KRIFormVendorContext, KriVisibleUser } from './kriForm.types';
import { mapLinkedRiskToSummary, mapRiskToSummary, mergeRiskSummaries } from './kriForm.utils';

interface UseKriLookupsArgs {
    debouncedRiskSearch: string;
    debouncedVendorSearch: string;
    isEdit: boolean;
    riskId: number | undefined;
    selectedCategory: string;
    selectedDeptId: string;
    selectedProcess: string;
    showOnlyVendorLinkedRisks: boolean;
    vendorContext: KRIFormVendorContext | null;
}

type GenericRiskLookupArgs = Pick<
    UseKriLookupsArgs,
    'debouncedRiskSearch' | 'isEdit' | 'selectedCategory' | 'selectedDeptId' | 'selectedProcess' | 'showOnlyVendorLinkedRisks'
> & { hasVendorContext: boolean };

function useGenericRiskLookup({
    debouncedRiskSearch, hasVendorContext, isEdit, selectedCategory, selectedDeptId, selectedProcess, showOnlyVendorLinkedRisks,
}: GenericRiskLookupArgs) {
    const [genericRisks, setGenericRisks] = useState<RiskSummary[]>([]);
    const [isLoadingGenericRisks, setIsLoadingGenericRisks] = useState(false);
    const [lookupErrorKey, setLookupErrorKey] = useState<string | null>(null);
    const requestRef = useRef(0);

    useEffect(() => {
        if (isEdit || (hasVendorContext && showOnlyVendorLinkedRisks)) {
            requestRef.current += 1;
            setGenericRisks([]);
            setIsLoadingGenericRisks(false);
            return;
        }
        let cancelled = false;
        const requestId = ++requestRef.current;
        const loadRisks = async () => {
            try {
                setIsLoadingGenericRisks(true);
                setLookupErrorKey(null);
                const response = await riskApi.getRisks({
                    offset: 0,
                    limit: 50,
                    search: debouncedRiskSearch.trim() || undefined,
                    department_id: selectedDeptId ? parseInt(selectedDeptId, 10) : undefined,
                    process: selectedProcess || undefined,
                    category: selectedCategory || undefined,
                    lifecycle: 'active',
                });
                if (cancelled || requestRef.current !== requestId) return;
                setGenericRisks(response?.items ?? []);
            } catch {
                if (cancelled || requestRef.current !== requestId) return;
                setGenericRisks([]);
                setLookupErrorKey('errorKeys.request_failed');
            } finally {
                if (!cancelled && requestRef.current === requestId) setIsLoadingGenericRisks(false);
            }
        };
        void loadRisks();
        return () => { cancelled = true; };
    }, [debouncedRiskSearch, isEdit, selectedCategory, selectedDeptId, selectedProcess, showOnlyVendorLinkedRisks, hasVendorContext]);

    return { genericRisks, isLoadingGenericRisks, lookupErrorKey };
}

function useKriVendorLookup(debouncedVendorSearch: string) {
    const [isLoadingVendors, setIsLoadingVendors] = useState(false);
    const [vendorOptions, setVendorOptions] = useState<KRIVendorOption[]>([]);
    const requestRef = useRef(0);

    useEffect(() => {
        let cancelled = false;
        const requestId = ++requestRef.current;
        const loadVendors = async () => {
            try {
                setIsLoadingVendors(true);
                const response = await vendorApi.getVendors({
                    offset: 0, limit: 25, include_archived: true, search: debouncedVendorSearch.trim() || undefined,
                });
                if (cancelled || requestRef.current !== requestId) return;
                setVendorOptions(response.items.map((vendor) => ({
                    id: vendor.id, name: vendor.name, is_archived: vendor.is_archived,
                })));
            } catch {
                if (cancelled || requestRef.current !== requestId) return;
                setVendorOptions([]);
            } finally {
                if (!cancelled && requestRef.current === requestId) setIsLoadingVendors(false);
            }
        };
        void loadVendors();
        return () => { cancelled = true; };
    }, [debouncedVendorSearch]);

    return { isLoadingVendors, vendorOptions };
}

function useVendorLinkedRiskLookup(vendorContextVendorId: number | undefined) {
    const [isLoadingVendorLinkedRisks, setIsLoadingVendorLinkedRisks] = useState(vendorContextVendorId != null);
    const [vendorLinkedRiskIds, setVendorLinkedRiskIds] = useState<number[]>([]);
    const [vendorLinkedRisks, setVendorLinkedRisks] = useState<RiskSummary[]>([]);
    const requestRef = useRef(0);

    useEffect(() => {
        if (vendorContextVendorId == null) {
            requestRef.current += 1;
            setVendorLinkedRiskIds([]);
            setVendorLinkedRisks([]);
            setIsLoadingVendorLinkedRisks(false);
            return;
        }
        let cancelled = false;
        const requestId = ++requestRef.current;
        const loadVendorLinkedRisks = async () => {
            try {
                setIsLoadingVendorLinkedRisks(true);
                const linkedRisks = await vendorLinkApi.getLinkedRisks(vendorContextVendorId);
                if (cancelled || requestRef.current !== requestId) return;
                setVendorLinkedRiskIds(linkedRisks.map((risk) => risk.id));
                setVendorLinkedRisks(linkedRisks.map(mapLinkedRiskToSummary));
            } catch {
                if (cancelled || requestRef.current !== requestId) return;
                setVendorLinkedRiskIds([]);
                setVendorLinkedRisks([]);
            } finally {
                if (!cancelled && requestRef.current === requestId) setIsLoadingVendorLinkedRisks(false);
            }
        };
        void loadVendorLinkedRisks();
        return () => { cancelled = true; };
    }, [vendorContextVendorId]);

    return { isLoadingVendorLinkedRisks, vendorLinkedRiskIds, vendorLinkedRisks };
}

export function useKriLookups({
    debouncedRiskSearch, debouncedVendorSearch, isEdit, riskId, selectedCategory, selectedDeptId, selectedProcess, showOnlyVendorLinkedRisks, vendorContext,
}: UseKriLookupsArgs) {
    const [selectedRiskRecord, setSelectedRiskRecord] = useState<RiskSummary | null>(null);
    const [users, setUsers] = useState<KriVisibleUser[]>([]);
    const { genericRisks, isLoadingGenericRisks, lookupErrorKey } = useGenericRiskLookup({
        debouncedRiskSearch, hasVendorContext: Boolean(vendorContext), isEdit, selectedCategory, selectedDeptId, selectedProcess, showOnlyVendorLinkedRisks,
    });
    const { isLoadingVendors, vendorOptions } = useKriVendorLookup(debouncedVendorSearch);
    const { isLoadingVendorLinkedRisks, vendorLinkedRiskIds, vendorLinkedRisks } = useVendorLinkedRiskLookup(vendorContext?.vendorId);

    useEffect(() => {
        const controller = new AbortController();
        const loadUsers = async () => {
            try {
                const userList = await lookupApi.getRiskOwners({ limit: 200 }, { signal: controller.signal });
                if (!controller.signal.aborted) setUsers(userList);
            } catch (error) {
                if (!controller.signal.aborted && !isAbortError(error)) setUsers([]);
            }
        };
        void loadUsers();
        return () => { controller.abort(); };
    }, []);

    const knownRisks = useMemo(
        () => mergeRiskSummaries(genericRisks, vendorLinkedRisks),
        [genericRisks, vendorLinkedRisks],
    );

    useEffect(() => {
        if (!riskId) {
            setSelectedRiskRecord(null);
            return;
        }
        const existingRisk = knownRisks.find((risk) => risk.id === riskId);
        if (existingRisk) {
            setSelectedRiskRecord(existingRisk);
            return;
        }
        const controller = new AbortController();
        const loadSelectedRisk = async () => {
            try {
                const risk = await riskApi.getRisk(riskId, { signal: controller.signal });
                if (!controller.signal.aborted) setSelectedRiskRecord(mapRiskToSummary(risk));
            } catch (error) {
                if (!controller.signal.aborted && !isAbortError(error)) setSelectedRiskRecord(null);
            }
        };
        void loadSelectedRisk();
        return () => { controller.abort(); };
    }, [knownRisks, riskId]);

    return {
        genericRisks, isLoadingGenericRisks, isLoadingVendorLinkedRisks, isLoadingVendors,
        lookupErrorKey, selectedRiskRecord, users, vendorLinkedRiskIds, vendorLinkedRisks, vendorOptions,
    };
}
