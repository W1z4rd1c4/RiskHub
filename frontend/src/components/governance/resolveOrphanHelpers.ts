import { searchText } from '@/lib/searchText';
import { resolveCapabilityFlag } from '@/lib/capabilities';
import type { ControlRiskLink } from '@/types/control';
import type { OrphanedItem } from '@/types/orphanedItem';
import type { RiskSummary } from '@/types/risk';
import type { UserRead } from '@/types/user';

/**
 * Name of the seeded "Uncategorised" catch-all department (backend code `UNCAT`,
 * `scan_uncategorised_items`). The orphan payload carries only `department_name`,
 * so this is the single place the frontend compares against it (SM-11); callers
 * render the translated `governance.uncategorised` label, never this literal.
 */
export const UNCATEGORISED_DEPARTMENT_NAME = 'Uncategorised';

export function isUncategorisedDepartment(departmentName: string | null | undefined): boolean {
    return departmentName === UNCATEGORISED_DEPARTMENT_NAME;
}

export interface OrphanUserOption {
    id: number;
    name: string;
    email: string;
    department_id: number | null;
    department_name?: string;
    employee_type?: string;
    role_name?: string;
}

export interface OrphanDepartmentOption {
    id: number;
    name: string;
    code: string;
}

export type OrphanUserRead = UserRead & {
    department_name?: string;
    employee_type?: string;
};

export interface OrphanResolutionRequirements {
    isKri: boolean;
    requiresOwner: boolean;
    requiresRisk: boolean;
    requiresDepartment: boolean;
    shouldShowOwner: boolean;
    shouldShowRisk: boolean;
    shouldShowDepartment: boolean;
}

export function toActiveUserOptions(users: OrphanUserRead[]): OrphanUserOption[] {
    return users
        .filter((user) => user.is_active)
        .map((user) => ({
            id: user.id,
            name: user.name,
            email: user.email,
            department_id: user.department_id,
            department_name: user.department_name,
            employee_type: user.employee_type,
            role_name: user.role?.display_name || user.role?.name,
        }));
}

export function filterRisks(
    risks: RiskSummary[],
    searchQuery: string,
    selectedRiskDepartment: string,
): RiskSummary[] {
    const normalizedSearch = searchText(searchQuery);
    return risks.filter((risk) => {
        const matchesSearch = !normalizedSearch
            || searchText(risk.name).includes(normalizedSearch)
            || searchText(risk.risk_id_code).includes(normalizedSearch)
            || searchText(risk.process).includes(normalizedSearch)
            || searchText(risk.category).includes(normalizedSearch)
            || searchText(risk.description).includes(normalizedSearch)
            || searchText(risk.department_name).includes(normalizedSearch);
        const matchesDepartment = !selectedRiskDepartment || risk.department_name === selectedRiskDepartment;
        return matchesSearch && matchesDepartment;
    });
}

export function uniqueRiskDepartments(risks: RiskSummary[]): string[] {
    return [...new Set(risks.map((risk) => risk.department_name).filter(Boolean))].sort() as string[];
}

export function sortedAssignableUsers(
    users: OrphanUserOption[],
    searchQuery: string,
    selectedDepartmentFilter: string | null,
    orphanDepartmentName: string | null,
): OrphanUserOption[] {
    const normalizedSearch = searchText(searchQuery);
    const filteredUsers = users.filter((user) => {
        const matchesSearch = !normalizedSearch
            || searchText(user.name).includes(normalizedSearch)
            || searchText(user.email).includes(normalizedSearch);
        const matchesDepartment = !selectedDepartmentFilter || user.department_name === selectedDepartmentFilter;
        return matchesSearch && matchesDepartment;
    });

    return [...filteredUsers].sort((left, right) => {
        if (orphanDepartmentName) {
            const leftDepartmentMatch = left.department_name === orphanDepartmentName;
            const rightDepartmentMatch = right.department_name === orphanDepartmentName;
            if (leftDepartmentMatch && !rightDepartmentMatch) {
                return -1;
            }
            if (!leftDepartmentMatch && rightDepartmentMatch) {
                return 1;
            }
            if (leftDepartmentMatch && rightDepartmentMatch) {
                if (left.employee_type === 'head' && right.employee_type !== 'head') {
                    return -1;
                }
                if (left.employee_type !== 'head' && right.employee_type === 'head') {
                    return 1;
                }
            }
        }
        return left.name.localeCompare(right.name);
    });
}

export function getOrphanResolutionRequirements(
    orphan: OrphanedItem,
    linkedRisks: ControlRiskLink[],
    isInitialized: boolean,
): OrphanResolutionRequirements {
    const isKri = orphan.item_type === 'kri';
    const requiresOwner = resolveCapabilityFlag(orphan.capabilities, 'requires_owner');
    const requiresRisk = resolveCapabilityFlag(orphan.capabilities, 'requires_risk');
    const requiresDepartment = resolveCapabilityFlag(orphan.capabilities, 'requires_department');
    const shouldShowRisk = requiresRisk || (
        orphan.item_type === 'control' && isInitialized && linkedRisks.length === 0
    );
    return {
        isKri,
        requiresOwner,
        requiresRisk,
        requiresDepartment,
        shouldShowOwner: requiresOwner,
        shouldShowRisk,
        shouldShowDepartment: (orphan.item_type === 'process' || orphan.item_type === 'asset') && requiresDepartment,
    };
}

export function canSubmitOrphanResolution({
    isInitialized,
    isSubmitting,
    orphan,
    requirements,
    selectedDepartmentId,
    selectedRiskId,
    selectedUserId,
}: {
    isInitialized: boolean;
    isSubmitting: boolean;
    orphan: OrphanedItem;
    requirements: OrphanResolutionRequirements;
    selectedDepartmentId: number | null;
    selectedRiskId: number | null;
    selectedUserId: number | null;
}): boolean {
    if (!isInitialized || isSubmitting) {
        return false;
    }
    if (requirements.shouldShowRisk && !selectedRiskId) {
        return false;
    }
    if (requirements.shouldShowOwner && !selectedUserId) {
        return false;
    }
    if (requirements.requiresDepartment && !selectedDepartmentId) {
        return false;
    }
    if (orphan.item_type === 'control' && !selectedUserId && !selectedDepartmentId) {
        return false;
    }
    if (!requirements.isKri && orphan.item_type !== 'control' && !selectedUserId) {
        return false;
    }
    return true;
}
