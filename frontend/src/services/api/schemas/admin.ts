import type {
    ActiveSession,
    AdminConsoleCapabilities,
    DirectoryCheckAllResponse,
    DirectoryBreakGlassResponse,
    DirectoryCheckResult,
    DocumentationEntry,
    DocumentationResponse,
    LogConfig,
    OutboxFailureSummary,
    OutboxStatus,
    RecentLogEntry,
    RecentLogsResponse,
    SchedulerJobRunSummary,
    SchedulerStatus,
    SystemHealth,
    SystemStats,
    TechnicalLogEntry,
} from '@/services/admin/adminTypes';

import { passthroughObject, stringArraySchema, unknownRecordSchema, z } from './common';

export const systemHealthSchema: z.ZodType<SystemHealth> = passthroughObject({
    external_directory: z.enum(['not_applicable', 'unchecked']).optional(),
    identity_binding: passthroughObject({
        installation_id: z.string(),
        auth_mode: z.enum(['password', 'microsoft_sso']),
        tenant_id: z.string().nullable(),
        contract_version: z.number(),
    }).nullable().optional(),
    database_status: z.string(),
    database_latency_ms: z.number(),
    uptime_seconds: z.number(),
    memory_usage_mb: z.number(),
    last_check: z.string(),
});
export const systemStatsSchema: z.ZodType<SystemStats> = passthroughObject({
    total_users: z.number(),
    active_users_24h: z.number(),
    total_risks: z.number(),
    total_controls: z.number(),
    total_kris: z.number(),
    pending_approvals: z.number(),
});
export const adminConsoleCapabilitiesSchema: z.ZodType<AdminConsoleCapabilities> = passthroughObject({
    can_revoke_sessions: z.boolean(),
    can_run_directory_check_all: z.boolean(),
    can_update_log_config: z.boolean(),
    can_export_loaded_audit_logs: z.boolean(),
});
export const schedulerJobRunSummarySchema: z.ZodType<SchedulerJobRunSummary> =
    passthroughObject({
        job_name: z.string(),
        run_id: z.string(),
        status: z.string(),
        trigger_type: z.string(),
        instance_id: z.string(),
        scheduled_for: z.string().nullable(),
        started_at: z.string(),
        finished_at: z.string().nullable(),
        duration_ms: z.number().nullable(),
        result_json: unknownRecordSchema.nullable(),
        error_message: z.string().nullable(),
    });
export const schedulerStatusSchema: z.ZodType<SchedulerStatus> = passthroughObject({
    process_role: z.string(),
    instance_id: z.string(),
    process_started_at: z.string(),
    scheduler_enabled: z.boolean(),
    scheduler_running: z.boolean(),
    lock_provider: z.string().nullable(),
    lock_acquired: z.boolean(),
    current_owner_instance_id: z.string().nullable(),
    latest_runs: z.array(schedulerJobRunSummarySchema),
    running_jobs: z.array(schedulerJobRunSummarySchema),
});
export const outboxFailureSummarySchema: z.ZodType<OutboxFailureSummary> = passthroughObject({
    id: z.string(),
    event_type: z.string(),
    status: z.string(),
    attempt_count: z.number(),
    available_at: z.string(),
    created_at: z.string(),
    locked_by: z.string().nullable(),
    last_error: z.string().nullable(),
});
export const outboxStatusSchema: z.ZodType<OutboxStatus> = passthroughObject({
    pending_count: z.number(),
    processing_count: z.number(),
    dead_letter_count: z.number(),
    oldest_pending_age_seconds: z.number().nullable(),
    last_dispatch_started_at: z.string().nullable(),
    last_dispatch_finished_at: z.string().nullable(),
    last_dispatch_status: z.string().nullable(),
    last_dispatch_processed: z.number().nullable(),
    last_dispatch_error: z.string().nullable(),
    recent_failures: z.array(outboxFailureSummarySchema),
});
export const technicalLogEntrySchema: z.ZodType<TechnicalLogEntry> = passthroughObject({
    id: z.number(),
    timestamp: z.string(),
    level: z.enum(['INFO', 'WARNING', 'ERROR']),
    event_type: z.string(),
    user_name: z.string().nullable(),
    user_email: z.string().nullable(),
    entity_type: z.string().nullable(),
    description: z.string().nullable(),
});
export const technicalLogEntryArraySchema = z.array(technicalLogEntrySchema);
export const recentLogEntrySchema: z.ZodType<RecentLogEntry> = passthroughObject({
    timestamp: z.string().nullable(),
    level: z.string().nullable(),
    event: z.string().nullable(),
    logger_name: z.string().nullable(),
    request_id: z.string().nullable(),
    user_id: z.number().nullable(),
    client_ip: z.string().nullable(),
    feature: z.string().nullable(),
    extra: unknownRecordSchema,
});
export const recentLogsResponseSchema: z.ZodType<RecentLogsResponse> = passthroughObject({
    entries: z.array(recentLogEntrySchema),
    total_lines: z.number(),
    file_path: z.string(),
});
export const logConfigSchema: z.ZodType<LogConfig> = passthroughObject({
    app_log_rotation_size_mb: z.number(),
    app_log_retention_count: z.number(),
    audit_log_rotation_size_mb: z.number(),
    audit_log_retention_count: z.number(),
});
export const documentationEntrySchema: z.ZodType<DocumentationEntry> = passthroughObject({
    id: z.string(),
    slug: z.string(),
    title: z.string(),
    summary: z.string().nullable(),
    version: z.string().nullable(),
    last_updated: z.string().nullable(),
    source_of_truth: z.string().nullable(),
    content: z.string(),
    audience: z.enum(['admin', 'user']),
    tags: stringArraySchema,
});
export const documentationResponseSchema: z.ZodType<DocumentationResponse> = passthroughObject({
    documents: z.array(documentationEntrySchema),
});
export const activeSessionSchema: z.ZodType<ActiveSession> = passthroughObject({
    user_id: z.number(),
    user_name: z.string(),
    user_email: z.string(),
    role: z.string(),
    department: z.string().nullable(),
    last_activity: z.string(),
    is_active: z.boolean(),
    active_sessions: z.number(),
    last_login: z.string().nullable(),
});
export const activeSessionArraySchema = z.array(activeSessionSchema);
export const directoryCheckResultSchema: z.ZodType<DirectoryCheckResult> = passthroughObject({
    user_id: z.number(),
    email: z.string(),
    status: z.enum(['active', 'deprovisioned', 'suspended', 'inactive', 'error', 'skipped']),
    reason: z.string().nullable(),
    revoked_sessions: z.number(),
    orphaned_items_flagged: z.number(),
});
export const directoryCheckAllResponseSchema: z.ZodType<DirectoryCheckAllResponse> =
    passthroughObject({
        checked: z.number(),
        deprovisioned: z.number(),
        active: z.number(),
        suspended: z.number(),
        inactive: z.number(),
        errors: z.number(),
        skipped: z.number(),
        results: z.array(directoryCheckResultSchema),
    });
export const directoryBreakGlassResponseSchema: z.ZodType<DirectoryBreakGlassResponse> =
    passthroughObject({
        status: z.literal('success'),
        user_id: z.number(),
    });

export const integrationSchema = z.object({
    enabled: z.boolean(),
    revision: z.number().int().nonnegative(),
    state: z.enum(['disabled', 'setup', 'ready']),
    reason: z.enum(['missing', 'invalid', 'identity', 'verification', 'qualification', 'approval', 'verified']),
    version: z.string(),
    workspace: z.string().nullable(),
    candidate: z.string().nullable(),
    checks: z.record(z.string(), z.record(z.string(), z.enum(['pending', 'verified', 'failed', 'transient']))),
    can_approve: z.boolean(),
    rehearsal: z.boolean(),
});

export const integrationLimitsSchema = z.object({
    revision: z.number().int().nonnegative(),
    blocked: z.array(z.string()),
    choices: z.array(z.string()),
});

export const linkedAccountsSchema = z.array(z.object({
    connection: z.string().uuid(),
    reference: z.string(),
    account: z.string(),
    email: z.string(),
    active: z.boolean(),
    created_at: z.string(),
    last_used: z.string().nullable(),
    surface: z.string().nullable(),
}));

export const integrationActivitySchema = z.array(z.object({
    reference: z.string().nullable(),
    correlation: z.string().uuid(),
    occurred_at: z.string(),
    actor: z.string().nullable(),
    surface: z.string(),
    operation: z.string(),
    outcome: z.string(),
}));
