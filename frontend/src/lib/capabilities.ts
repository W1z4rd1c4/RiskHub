export function resolveCapability(backendValue: boolean | null | undefined): boolean {
    return backendValue === true;
}

export function resolveCapabilityFlag<T extends object, K extends keyof T>(
    capabilities: T | null | undefined,
    key: K,
): boolean {
    return resolveCapability(capabilities?.[key] as boolean | null | undefined);
}

interface PendingChangeCapabilities {
    has_pending_delete_approval?: boolean;
    has_pending_update_approval?: boolean;
}

/** Record status and the state of a proposed change are independent. */
export function pendingChangeKind(capabilities: PendingChangeCapabilities | null | undefined) {
    const archive = resolveCapabilityFlag(capabilities, 'has_pending_delete_approval');
    const update = resolveCapabilityFlag(capabilities, 'has_pending_update_approval');
    if (archive && update) return 'both';
    if (archive) return 'archive';
    return update ? 'update' : null;
}

interface ArchiveCapabilities {
    can_archive_immediately: boolean;
    can_request_archive_approval: boolean;
}

export function canArchive<T extends ArchiveCapabilities>(
    capabilities: T | null | undefined,
): boolean {
    return (
        resolveCapabilityFlag(capabilities, 'can_archive_immediately')
        || resolveCapabilityFlag(capabilities, 'can_request_archive_approval')
    );
}
