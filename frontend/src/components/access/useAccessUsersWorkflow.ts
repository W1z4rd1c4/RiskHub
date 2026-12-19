import { useMemo } from 'react';

import i18n from '@/i18n';
import { toSafeT, useTranslation } from '@/i18n/hooks';
import { resolveCapabilityFlag } from '@/lib/capabilities';
import type { AccessUserRead } from '@/types/access';

export type AccessUsersWorkflowState = {
    importedUserTransition: ImportedUserTransition | null;
    actionModelsByUserId: Map<number, AccessUserActionModel>;
    presentationModelsByUserId: Map<number, AccessUserPresentationModel>;
};

export type AccessUserActionModel = {
    canEdit: boolean;
    canDeactivate: boolean;
    canReactivate: boolean;
    canBreakGlassEnable: boolean;
    canRunDirectoryCheck: boolean;
};

export type AccessUserPresentationModel = {
    safeName: string;
    emailText: string;
    roleText: string;
    departmentText: string;
    scopeText: string;
    directoryStatus: string | null;
};

type ImportedUserTransition = {
    user: AccessUserRead;
    messageName: string;
};

type AccessUsersWorkflowOptions = {
    isAccessMode: boolean;
    importedUserId?: number | null;
    importedUserName?: string | null;
    users: AccessUserRead[];
};

type AccessUserActionModelOptions = {
    defaultAllowed?: boolean;
};

type AccessUserTranslator = (key: string) => string;

const defaultTranslate: AccessUserTranslator = (key) => toSafeT(i18n.t)(key);

function resolveStatusChangeCapability(
    capabilities: AccessUserRead['capabilities'],
    defaultAllowed: boolean,
): boolean {
    if (!capabilities) {
        return defaultAllowed;
    }
    if (Object.prototype.hasOwnProperty.call(capabilities, 'can_change_active_status')) {
        return resolveCapabilityFlag(capabilities, 'can_change_active_status');
    }
    if (Object.prototype.hasOwnProperty.call(capabilities, 'can_deactivate')) {
        return resolveCapabilityFlag(capabilities, 'can_deactivate');
    }
    return defaultAllowed;
}

export function buildAccessUserActionModel(
    user: AccessUserRead,
    options: AccessUserActionModelOptions = {},
): AccessUserActionModel {
    const capabilities = user.capabilities;
    const defaultAllowed = options.defaultAllowed ?? true;
    const canChangeStatus = resolveStatusChangeCapability(capabilities, defaultAllowed);

    const canEdit = capabilities
        ? resolveCapabilityFlag(capabilities, 'can_edit_business_access')
            || resolveCapabilityFlag(capabilities, 'can_edit_identity')
            || resolveCapabilityFlag(capabilities, 'can_edit_role')
        : defaultAllowed;

    return {
        canEdit,
        canDeactivate: Boolean(user.is_active && canChangeStatus),
        canReactivate: Boolean(!user.is_active && canChangeStatus),
        canBreakGlassEnable: resolveCapabilityFlag(capabilities, 'can_break_glass_enable'),
        canRunDirectoryCheck: resolveCapabilityFlag(capabilities, 'can_check_directory'),
    };
}

export function buildAccessUserPresentationModel(
    user: AccessUserRead,
    t: AccessUserTranslator = defaultTranslate,
): AccessUserPresentationModel {
    return {
        safeName: user.name?.trim() || t('common:fallbacks.unknown_user'),
        emailText: user.email?.trim() || t('common:fallbacks.unknown_email'),
        roleText: user.role?.display_name || user.role?.name || t('common:fallbacks.unknown_role'),
        departmentText: user.department_name || t('common:fallbacks.unknown_department'),
        scopeText: user.scope_label || user.access_scope,
        directoryStatus: user.directory_sync_status ?? null,
    };
}

export function resolveImportedUserTransition({
    isAccessMode,
    importedUserId,
    importedUserName,
    users,
}: AccessUsersWorkflowOptions): ImportedUserTransition | null {
    if (!isAccessMode || !importedUserId || users.length === 0) {
        return null;
    }

    const importedUser = users.find((candidate) => candidate.id === importedUserId);
    if (!importedUser) {
        return null;
    }

    return {
        user: importedUser,
        messageName: importedUserName ?? importedUser.name,
    };
}

export function useAccessUsersWorkflow(options: AccessUsersWorkflowOptions): AccessUsersWorkflowState {
    const { importedUserId, importedUserName, isAccessMode, users } = options;
    const { t } = useTranslation('common');
    const importedUserTransition = useMemo(
        () => resolveImportedUserTransition({ importedUserId, importedUserName, isAccessMode, users }),
        [importedUserId, importedUserName, isAccessMode, users],
    );
    const actionModelsByUserId = useMemo(
        () => new Map(users.map((user) => [user.id, buildAccessUserActionModel(user, { defaultAllowed: false })])),
        [users],
    );
    const presentationModelsByUserId = useMemo(
        () => new Map(users.map((user) => [user.id, buildAccessUserPresentationModel(user, t)])),
        [t, users],
    );

    return {
        actionModelsByUserId,
        importedUserTransition,
        presentationModelsByUserId,
    };
}
