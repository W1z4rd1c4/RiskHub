import { useEffect, useMemo, useRef, useState } from 'react';

import { getKriDraftValidationErrorKey } from '@/components/kri/kriFormValidation';
import type { KRIVendorOption } from '@/components/kri/KRIVendorSelector';
import { useDebouncedValue } from '@/hooks/useDebouncedValue';
import { translateUiMessage, useTranslation } from '@/i18n/hooks';
import { isAbortError } from '@/services/api/requestRuntime';
import { apiClient, ApiClientError } from '@/services/apiClient';
import { logError } from '@/services/logger';
import { lookupApi } from '@/services/lookupApi';
import { vendorApi } from '@/services/vendorApi';
import type { KeyRiskIndicator } from '@/types/kri';

import type { KriModalFormData, KriOwnerOption, KRIModalProps } from './kriModalTypes';

function mergeVendorOptions(
    current: KRIVendorOption[],
    incoming: KRIVendorOption[],
): KRIVendorOption[] {
    const merged = new Map<number, KRIVendorOption>();
    for (const vendor of current) {
        merged.set(vendor.id, vendor);
    }
    for (const vendor of incoming) {
        merged.set(vendor.id, vendor);
    }
    return [...merged.values()].sort((left, right) => left.name.localeCompare(right.name));
}

function syncSelectedVendorOptions(
    vendorIds: number[],
    current: KRIVendorOption[],
    incoming: KRIVendorOption[],
): KRIVendorOption[] {
    return mergeVendorOptions(
        current.filter((vendor) => vendorIds.includes(vendor.id)),
        incoming.filter((vendor) => vendorIds.includes(vendor.id)),
    );
}

function formDataFromKri(kri: KeyRiskIndicator): KriModalFormData {
    return {
        metric_name: kri.metric_name,
        description: kri.description,
        current_value: kri.current_value,
        lower_limit: kri.lower_limit,
        upper_limit: kri.upper_limit,
        unit: kri.unit,
        frequency: kri.frequency || 'quarterly',
        reporting_owner_id: kri.reporting_owner_id ?? undefined,
    };
}

function vendorOptionsFromKri(kri: KeyRiskIndicator): KRIVendorOption[] {
    return (kri.linked_vendors ?? []).map((vendor) => ({
        id: vendor.id,
        name: vendor.name,
        is_archived: vendor.is_archived,
    }));
}

export function createKriModalSnapshot(
    formData: KriModalFormData,
    selectedVendorIds: number[],
): string {
    return JSON.stringify([
        formData.metric_name ?? '',
        formData.description ?? '',
        formData.lower_limit ?? null,
        formData.upper_limit ?? null,
        formData.unit ?? '',
        formData.frequency ?? '',
        formData.reporting_owner_id ?? null,
        [...selectedVendorIds].sort((left, right) => left - right),
    ]);
}

function errorKeyFromUnknown(err: unknown): string {
    if (err instanceof ApiClientError) {
        return apiClient.toUiMessageKey(err);
    }
    return 'errorKeys.save_kri_failed';
}

export function useKriModalState({
    isOpen,
    kri,
    onClose,
    onSave,
}: KRIModalProps) {
    const { t } = useTranslation(['kris', 'errorKeys']);
    const initialVendorOptions = vendorOptionsFromKri(kri);
    const [isSaving, setIsSaving] = useState(false);
    const [errorKey, setErrorKey] = useState<string | null>(null);
    const [vendorSearch, setVendorSearch] = useState('');
    const debouncedVendorSearch = useDebouncedValue(vendorSearch, 300);
    const [isLoadingVendors, setIsLoadingVendors] = useState(false);
    const [vendorOptions, setVendorOptions] = useState<KRIVendorOption[]>([]);
    const [selectedVendorIds, setSelectedVendorIds] = useState<number[]>(
        () => initialVendorOptions.map((vendor) => vendor.id),
    );
    const [selectedVendorOptions, setSelectedVendorOptions] = useState<KRIVendorOption[]>(
        () => initialVendorOptions,
    );
    const [formData, setFormData] = useState<KriModalFormData>(
        () => formDataFromKri(kri),
    );
    const [users, setUsers] = useState<KriOwnerOption[]>([]);
    const vendorRequestRef = useRef(0);

    useEffect(() => {
        setFormData(formDataFromKri(kri));
        const linkedVendorOptions = vendorOptionsFromKri(kri);
        setSelectedVendorIds(linkedVendorOptions.map((vendor) => vendor.id));
        setSelectedVendorOptions(linkedVendorOptions);
        setVendorSearch('');
        setErrorKey(null);
    }, [kri, isOpen]);

    useEffect(() => {
        const controller = new AbortController();
        async function loadUsers() {
            try {
                const userList = await lookupApi.getRiskOwners(
                    { limit: 200 },
                    { signal: controller.signal },
                );
                if (controller.signal.aborted) {
                    return;
                }
                setUsers(userList);
            } catch (err) {
                if (controller.signal.aborted || isAbortError(err)) {
                    return;
                }
                logError('Error loading users:', err);
            }
        }
        void loadUsers();
        return () => {
            controller.abort();
        };
    }, []);

    useEffect(() => {
        if (!isOpen) {
            vendorRequestRef.current += 1;
            setIsLoadingVendors(false);
            return;
        }

        let cancelled = false;
        const requestId = ++vendorRequestRef.current;

        async function loadVendors() {
            try {
                setIsLoadingVendors(true);
                const response = await vendorApi.getVendors({
                    offset: 0,
                    limit: 25,
                    include_archived: true,
                    search: debouncedVendorSearch.trim() || undefined,
                });
                if (cancelled || vendorRequestRef.current !== requestId) {
                    return;
                }
                setVendorOptions(
                    response.items.map((vendor) => ({
                        id: vendor.id,
                        name: vendor.name,
                        is_archived: vendor.is_archived,
                    })),
                );
            } catch (err) {
                if (cancelled || vendorRequestRef.current !== requestId) {
                    return;
                }
                logError('Error loading vendors for KRI modal:', err);
            } finally {
                if (!cancelled && vendorRequestRef.current === requestId) {
                    setIsLoadingVendors(false);
                }
            }
        }
        void loadVendors();
        return () => {
            cancelled = true;
        };
    }, [debouncedVendorSearch, isOpen]);

    useEffect(() => {
        if (vendorOptions.length === 0) {
            return;
        }
        setSelectedVendorOptions((current) => {
            const next = syncSelectedVendorOptions(selectedVendorIds, current, vendorOptions);
            const changed = next.length !== current.length
                || next.some((vendor, index) => (
                    vendor.id !== current[index]?.id
                    || vendor.name !== current[index]?.name
                    || vendor.is_archived !== current[index]?.is_archived
                ));
            return changed ? next : current;
        });
    }, [selectedVendorIds, vendorOptions]);

    const validationErrorKey = useMemo(
        () => getKriDraftValidationErrorKey(formData),
        [formData],
    );

    const error = useMemo(
        () => (errorKey ? translateUiMessage(t, errorKey) : null),
        [errorKey, t],
    );

    function updateFormData(update: KriModalFormData) {
        setFormData((current) => ({ ...current, ...update }));
    }

    function clearError() {
        setErrorKey(null);
    }

    function handleSelectedVendorIdsChange(vendorIds: number[]) {
        setSelectedVendorIds(vendorIds);
        setSelectedVendorOptions((current) =>
            syncSelectedVendorOptions(vendorIds, current, vendorOptions),
        );
        setErrorKey(null);
    }

    async function handleSave(acceptCurrentSnapshot?: () => void) {
        if (isSaving) {
            return;
        }
        const validationError = getKriDraftValidationErrorKey(formData);
        if (validationError) {
            setErrorKey(validationError);
            return;
        }

        try {
            setIsSaving(true);
            setErrorKey(null);
            // current_value is read-only here; values are recorded via KRIValueModal.
            const { current_value: _currentValue, ...data } = formData;
            await onSave(data, selectedVendorIds);
            acceptCurrentSnapshot?.();
            onClose();
        } catch (err) {
            logError('Save failed:', err);
            setErrorKey(errorKeyFromUnknown(err));
        } finally {
            setIsSaving(false);
        }
    }

    return {
        clearError,
        debouncedVendorSearch,
        error,
        formData,
        handleSave,
        handleSelectedVendorIdsChange,
        isLoadingVendors,
        isSaving,
        selectedVendorIds,
        selectedVendorOptions,
        setVendorSearch,
        updateFormData,
        users,
        validationErrorKey,
        vendorOptions,
        vendorSearch,
    };
}
