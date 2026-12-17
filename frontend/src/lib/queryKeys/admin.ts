export const adminKeys = {
    integration: () => ['adminIntegration'] as const,
    integrationDetails: (area: 'accounts' | 'activity' | 'limits', offset = 0) =>
        ['adminIntegration', area, offset] as const,
    sessions: () => ['adminSessions'] as const,
    capabilities: () => ['adminCapabilities'] as const,
    auditLogs: (lines: number, eventFilter: string) => ['adminAuditLogs', lines, eventFilter] as const,
    auditLogEventTypes: (lines: number) => ['adminAuditLogEventTypes', lines] as const,
    auditLogUsers: (auditUserIds: readonly number[]) => ['adminAuditLogUsers', auditUserIds] as const,
    health: () => ['adminHealth'] as const,
    schedulerStatus: () => ['adminSchedulerStatus'] as const,
    outboxStatus: () => ['adminOutboxStatus'] as const,
    stats: () => ['adminStats'] as const,
    logs: (eventFilter: string) => ['adminLogs', eventFilter] as const,
    logEventTypes: (limit: number) => ['adminLogEventTypes', limit] as const,
    logConfig: () => ['logConfig'] as const,
};
