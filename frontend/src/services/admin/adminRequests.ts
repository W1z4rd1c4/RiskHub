import { apiClient } from '@/services/apiClient';
import {
    activeSessionArraySchema,
    adminConsoleCapabilitiesSchema,
    integrationSchema,
    integrationActivitySchema,
    integrationLimitsSchema,
    linkedAccountsSchema,
    voidSchema,
    directoryBreakGlassResponseSchema,
    directoryCheckAllResponseSchema,
    directoryCheckResultSchema,
    documentationResponseSchema,
    logConfigSchema,
    outboxStatusSchema,
    recentLogsResponseSchema,
    schedulerStatusSchema,
    statusMessageSchema,
    systemHealthSchema,
    systemStatsSchema,
    technicalLogEntryArraySchema,
} from '@/services/api/schemas';

import type {
    LogConfig,
} from './adminTypes';

export const adminRequests = {
    getIntegration: (options?: { signal?: AbortSignal }) =>
        apiClient.get('/admin/ai-integration', { ...options, schema: integrationSchema }),

    configureIntegration: (change: { action: 'enable' | 'disable' | 'approve'; revision: number; candidate?: string | null }) =>
        apiClient.post('/admin/ai-integration', change, { schema: integrationSchema }),

    getIntegrationLimits: (signal?: AbortSignal) =>
        apiClient.get('/admin/ai-integration/limits', { schema: integrationLimitsSchema, signal }),

    setIntegrationLimits: (body: { revision: number; blocked: string[] }) =>
        apiClient.post('/admin/ai-integration/limits', body, { schema: integrationLimitsSchema }),

    getLinkedAccounts: (offset: number, signal?: AbortSignal) =>
        apiClient.get('/admin/ai-integration/connections', { schema: linkedAccountsSchema, params: { offset }, signal }),

    getIntegrationActivity: (offset: number, signal?: AbortSignal) =>
        apiClient.get('/admin/ai-integration/activity', { schema: integrationActivitySchema, params: { offset }, signal }),

    revokeConnection: (connection: string) =>
        apiClient.post('/admin/ai-integration/connections/' + encodeURIComponent(connection) + '/disconnect', {}, {
            schema: voidSchema,
        }),

    getSystemHealth: (options?: { signal?: AbortSignal }) =>
        apiClient.get('/admin/health', { ...options, schema: systemHealthSchema }),

    getSystemStats: () =>
        apiClient.get('/admin/stats', { schema: systemStatsSchema }),

    getCapabilities: () =>
        apiClient.get('/admin/capabilities', { schema: adminConsoleCapabilitiesSchema }),

    getSchedulerStatus: (options?: { signal?: AbortSignal }) =>
        apiClient.get('/admin/jobs/status', { ...options, schema: schedulerStatusSchema }),

    getOutboxStatus: (options?: { signal?: AbortSignal }) =>
        apiClient.get('/admin/outbox/status', { ...options, schema: outboxStatusSchema }),

    getTechnicalLogs: (params?: { event_type?: string; limit?: number }) =>
        apiClient.get('/admin/logs', { params, schema: technicalLogEntryArraySchema }),

    getRecentLogs: (params?: { lines?: number; level?: string }) =>
        apiClient.get('/admin/logs/recent', { params, schema: recentLogsResponseSchema }),

    getAuditLogs: (params?: { lines?: number; event_type?: string }) =>
        apiClient.get('/admin/logs/audit', { params, schema: recentLogsResponseSchema }),

    getLogConfig: () =>
        apiClient.get('/admin/logs/config', { schema: logConfigSchema }),

    updateLogConfig: (config: LogConfig) =>
        apiClient.post('/admin/logs/config', config, { schema: logConfigSchema }),

    getDocs: (locale: string = 'en') =>
        apiClient.get('/admin/docs', { params: { locale }, schema: documentationResponseSchema }),

    getActiveSessions: () =>
        apiClient.get('/admin/sessions', { schema: activeSessionArraySchema }),

    revokeSession: (userId: number) =>
        apiClient.post(`/admin/sessions/${userId}/revoke`, {}, { schema: statusMessageSchema }),

    checkDirectoryUser: (userId: number) =>
        apiClient.post(`/admin/directory/check-user/${userId}`, {}, {
            schema: directoryCheckResultSchema,
        }),

    checkAllDirectoryUsers: () =>
        apiClient.post('/admin/directory/check-all', {}, {
            schema: directoryCheckAllResponseSchema,
        }),

    breakGlassEnableDirectoryUser: (userId: number, payload: { reason: string; expires_in_hours: number }) =>
        apiClient.post(`/admin/directory/break-glass-enable/${userId}`, payload, {
            schema: directoryBreakGlassResponseSchema,
        }),
};
