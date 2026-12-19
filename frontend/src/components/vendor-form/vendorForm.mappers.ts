import { governedReasonRequirement } from '@/lib/governedReasonRequirement';
import { getRoleLabel } from '@/lib/roleLabels';
import { searchText } from '@/lib/searchText';
import type { SafeTFunction } from '@/i18n/hooks';
import type {
    Vendor,
    VendorCreate,
    VendorReplaceability,
    VendorType,
    VendorUpdate,
} from '@/types/vendor';
import { resolveCapabilityFlag } from '@/lib/capabilities';

import type { DepartmentLookup, VendorFormData, VendorFormField, VendorOption } from './vendorForm.types';
import { VENDOR_REGISTER_DATE_FIELDS, VENDOR_REGISTER_TEXT_FIELDS } from './vendorForm.types';

interface VendorApprovalScenario {
    isEnabled: boolean;
    requiresApproval: (key: string) => boolean;
}

export function vendorOwnerChangeRequiresApproval(
    vendor: Vendor | undefined,
    accountabilityChanged: boolean,
    scenario: VendorApprovalScenario,
): boolean {
    if (!accountabilityChanged) return false;
    if (scenario.isEnabled) return true;
    return resolveCapabilityFlag(vendor?.capabilities, 'protected_change_requires_approval');
}

export function vendorReasonFormState(
    vendor: Vendor | undefined,
    isEdit: boolean,
    accountabilityChanged: boolean,
    scenario: VendorApprovalScenario & { isLoading: boolean; isError: boolean },
) {
    const requirement = governedReasonRequirement(vendor);
    return {
        requestReasonRequired: (isEdit && requirement === 'required') || vendorOwnerChangeRequiresApproval(vendor, accountabilityChanged, scenario),
        unavailable: (isEdit && requirement === 'unavailable') || (accountabilityChanged && (scenario.isLoading || scenario.isError)),
        unavailableReasonFact: isEdit && requirement === 'unavailable',
    };
}

export function buildOwnerOptions(
    t: SafeTFunction,
    users: Array<{
        id: number;
        name: string;
        email?: string | null;
        department_name?: string | null;
        role_name?: string | null;
    }>,
): Array<{ value: string; label: string }> {
    return users.map((user) => ({
        value: String(user.id),
        label: [
            user.email ? `${user.name} — ${user.email}` : user.name,
            user.department_name,
            getRoleLabel(user.role_name, t),
        ].filter(Boolean).join(' · '),
    }));
}

export function buildDepartmentOptions(
    departments: DepartmentLookup[],
): Array<{ value: string; label: string }> {
    return departments.map((department) => ({
        value: String(department.id),
        label: department.code ? `${department.name} (${department.code})` : department.name,
    }));
}

export function filterSuggestions(items: string[], query: string | null | undefined): string[] {
    const normalizedQuery = searchText(query);
    return items.filter((item) => searchText(item).includes(normalizedQuery));
}

export function validateVendorFormFields(
    formData: VendorFormData,
    t: SafeTFunction,
): { field: VendorFormField | null; message: string | null } {
    if (!formData.name?.trim()) {
        return { field: 'name', message: t('errors.name_required') };
    }
    if (!formData.process?.trim()) {
        return { field: 'process', message: t('errors.process_required') };
    }
    if (!formData.department_id) {
        return { field: 'department_id', message: t('errors.department_required') };
    }
    if (!formData.outsourcing_owner_user_id) {
        return { field: 'outsourcing_owner_user_id', message: t('errors.owner_required') };
    }
    if (!formData.risk_score_1_5 || formData.risk_score_1_5 < 1 || formData.risk_score_1_5 > 5) {
        return { field: 'risk_score_1_5', message: t('errors.score_required') };
    }
    return { field: null, message: null };
}

function trimOrNull(value: string | null | undefined): string | null {
    const trimmed = value?.trim();
    return trimmed ? trimmed : null;
}

export function buildVendorPayload(formData: VendorFormData, _initialData?: Vendor): VendorCreate {
    const payload: VendorCreate = {
        name: formData.name?.trim() || '',
        legal_name: trimOrNull(formData.legal_name),
        registration_id: trimOrNull(formData.registration_id),
        country: trimOrNull(formData.country),
        website: trimOrNull(formData.website),
        description: trimOrNull(formData.description),
        process: formData.process?.trim() || '',
        subprocess: trimOrNull(formData.subprocess),
        department_id: formData.department_id ?? null,
        outsourcing_owner_user_id: formData.outsourcing_owner_user_id || 0,
        vendor_type: (formData.vendor_type || 'other') as VendorType,
        risk_score_1_5: formData.risk_score_1_5 || 3,
        supports_important_core_insurance_function: !!formData.supports_important_core_insurance_function,
        dora_relevant: !!formData.dora_relevant,
        is_significant_vendor: !!formData.is_significant_vendor,
        materiality_assessed_max_impact_pct_own_funds:
            formData.materiality_assessed_max_impact_pct_own_funds ?? null,
        replaceability: (formData.replaceability || null) as VendorReplaceability | null,
        has_alternative_providers: !!formData.has_alternative_providers,
        reference_occurrence_count: formData.reference_occurrence_count ?? null,
        reference_process_count: formData.reference_process_count ?? null,
    };

    for (const field of [...VENDOR_REGISTER_TEXT_FIELDS, ...VENDOR_REGISTER_DATE_FIELDS]) {
        payload[field] = trimOrNull(formData[field] as string | null | undefined);
    }

    return payload;
}

export function buildVendorUpdatePayload(
    formData: VendorFormData,
    initialData: Vendor,
): VendorUpdate {
    const current = buildVendorPayload(formData);
    const initial = buildVendorPayload(initialData);
    const update: VendorUpdate = {};

    for (const key of Object.keys(current) as Array<keyof VendorCreate>) {
        if (current[key] !== initial[key]) {
            update[key] = current[key] as never;
        }
    }

    return update;
}

export function getOwnerAutoDepartmentId(
    users: Array<{ id: number; department_id?: number | null }>,
    ownerId: unknown,
    currentDepartmentId: number | null | undefined,
): number | null | undefined {
    if (currentDepartmentId) {
        return currentDepartmentId;
    }
    const selectedUser = users.find((user) => user.id === ownerId);
    return selectedUser?.department_id ?? currentDepartmentId;
}

export function getSubprocessSuggestions(
    subprocessesByProcess: Record<string, string[]>,
    process: string | null | undefined,
    subprocessQuery: string | null | undefined,
): string[] {
    return filterSuggestions(subprocessesByProcess[process || ''] || [], subprocessQuery);
}

/** Keeps the record's current owner selectable when the lookup page does not include it. */
export function withCurrentOwnerOption(t: SafeTFunction, options: VendorOption[], vendor: Vendor | undefined): VendorOption[] {
    const owner = vendor?.outsourcing_owner;
    const ownerId = vendor?.outsourcing_owner_user_id;
    if (!ownerId || !owner || options.some((option) => option.value === String(ownerId))) {
        return options;
    }
    return [
        ...options,
        {
            value: String(ownerId),
            label: [`${owner.name} — ${owner.email}`, owner.department_name, getRoleLabel(owner.role_name, t)]
                .filter(Boolean)
                .join(' · '),
        },
    ];
}

/** Keeps the record's current department selectable when the lookup page does not include it. */
export function withCurrentDepartmentOption(options: VendorOption[], vendor: Vendor | undefined): VendorOption[] {
    const departmentId = vendor?.department_id;
    if (!departmentId || !vendor?.department_name || options.some((option) => option.value === String(departmentId))) {
        return options;
    }
    return [...options, { value: String(departmentId), label: vendor.department_name }];
}
