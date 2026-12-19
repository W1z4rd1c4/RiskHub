import type { DashboardOverview, DashboardSummary, DepartmentMetrics, IssueAgingResponse, IssueDashboardSummary, IssueSeverityBreakdownResponse, KRIBreachTrendPoint, RiskDistribution, RiskTrendPoint, ControlTrend } from '@/types/dashboard';
import type {
    ControlStats,
    DepartmentDetail,
    DepartmentSummary,
    RecentExecution,
} from '@/services/departmentApi';
import type {
    DashboardCommitteeSummary,
    DashboardMetricChange,
    DashboardQuarterlyComparison,
    DashboardRiskByCellItem,
} from '@/services/dashboardApi';

import {
    numberRecordSchema,
    passthroughObject,
    z,
} from '../common';

export const departmentSummarySchema: z.ZodType<DepartmentSummary> = passthroughObject({
    id: z.number(),
    name: z.string(),
    code: z.string(),
    // The server withholds each aggregate independently of access to the department.
    user_count: z.number().nullable(),
    risk_count: z.number().nullable(),
    high_risk_count: z.number().nullable(),
    control_count: z.number().nullable(),
    kri_count: z.number().nullable(),
    breaching_kri_count: z.number().nullable(),
    total_net_score: z.number().nullable(),
});
export const departmentSummaryArraySchema = z.array(departmentSummarySchema);
const riskDistributionBucketSchema: z.ZodType<RiskDistribution> = passthroughObject({
    distribution: z.array(
        passthroughObject({
            probability: z.number(),
            impact: z.number(),
            count: z.number(),
        }),
    ),
});
const controlStatsSchema: z.ZodType<ControlStats> = passthroughObject({
    total: z.number(),
    active: z.number(),
    inactive: z.number(),
    by_form: numberRecordSchema,
    by_frequency: numberRecordSchema,
});
const recentExecutionSchema: z.ZodType<RecentExecution> = passthroughObject({
    id: z.number(),
    control_id: z.number(),
    control_name: z.string(),
    result: z.string(),
    executed_at: z.string(),
    executed_by: z.string(),
});
export const departmentDetailSchema: z.ZodType<DepartmentDetail> = passthroughObject({
    id: z.number(),
    name: z.string(),
    code: z.string(),
    description: z.string().nullable().optional(),
    created_at: z.string(),
    updated_at: z.string(),
    user_count: z.number().nullable(),
    risk_count: z.number().nullable(),
    high_risk_count: z.number().nullable(),
    control_count: z.number().nullable(),
    attention_control_count: z.number().nullable(),
    kri_count: z.number().nullable(),
    kri_monitoring_counts: numberRecordSchema.nullable(),
    risk_distribution: passthroughObject({
        low: z.number(),
        medium: z.number(),
        high: z.number(),
        critical: z.number(),
    }).nullable(),
    risk_by_status: numberRecordSchema.nullable(),
    control_stats: controlStatsSchema.nullable(),
    recent_executions: z.array(recentExecutionSchema).nullable(),
    open_issue_count: z.number().nullable(),
    critical_process_count: z.number().nullable(),
    cif_process_count: z.number().nullable(),
    critical_asset_count: z.number().nullable(),
    legacy_asset_count: z.number().nullable(),
    critical_vendor_count: z.number().nullable(),
    dora_vendor_count: z.number().nullable(),
});

export const dashboardSummarySchema: z.ZodType<DashboardSummary> = passthroughObject({
    total_controls: z.number(),
    controls_by_status: numberRecordSchema,
    controls_by_form: numberRecordSchema,
    controls_by_frequency: numberRecordSchema,
    total_risks: z.number(),
    risks_by_status: numberRecordSchema,
    critical_risks_count: z.number(),
    average_net_risk_score: z.number(),
    risk_thresholds: passthroughObject({
        critical: z.number(),
        high: z.number(),
        medium: z.number(),
    }),
    total_vendors: z.number().optional(),
    high_risk_vendors_count: z.number().optional(),
});
export const departmentMetricsSchema: z.ZodType<DepartmentMetrics> = passthroughObject({
    department_id: z.number(),
    department_name: z.string(),
    control_count: z.number(),
    risk_count: z.number(),
    high_risk_count: z.number(),
    audited_control_count: z.number(),
    breaching_kri_count: z.number(),
    total_kri_count: z.number(),
    compliance_rate: z.number(),
});
export const riskDistributionSchema: z.ZodType<RiskDistribution> = riskDistributionBucketSchema;
export const controlTrendSchema: z.ZodType<ControlTrend> = passthroughObject({
    period: z.string(),
    execution_count: z.number(),
});
export const riskTrendPointSchema: z.ZodType<RiskTrendPoint> = passthroughObject({
    period: z.string(),
    total_new: z.number(),
    critical_new: z.number(),
});
export const kriBreachTrendPointSchema: z.ZodType<KRIBreachTrendPoint> = passthroughObject({
    period: z.string(),
    total_entries: z.number(),
    breached_entries: z.number(),
});
export const issueDashboardSummarySchema: z.ZodType<IssueDashboardSummary> = passthroughObject({
    open_issues: z.number(),
    overdue_issues: z.number(),
    high_severity_open: z.number(),
    median_days_open: z.number(),
});
export const issueAgingResponseSchema: z.ZodType<IssueAgingResponse> = passthroughObject({
    buckets: z.array(
        passthroughObject({
            bucket: z.string(),
            count: z.number(),
        }),
    ),
});
export const issueSeverityBreakdownResponseSchema: z.ZodType<IssueSeverityBreakdownResponse> =
    passthroughObject({
        items: z.array(
            passthroughObject({
                severity: z.string(),
                count: z.number(),
            }),
        ),
    });
export const dashboardOverviewCapabilitiesSchema = passthroughObject({
    can_read: z.boolean(),
    can_view_issue_metrics: z.boolean(),
    can_view_committee: z.boolean(),
    can_view_vendor_metrics: z.boolean(),
    can_use_department_filter: z.boolean(),
    can_export_or_report: z.boolean(),
});
export const dashboardFilterScopeSchema = passthroughObject({
    department_applies_to_all_scoped_panels: z.boolean(),
    risk_level_applies_to: z.array(z.string()),
    control_filters_apply_to: z.array(z.string()),
    unaffected_by_risk_control: z.array(z.enum(['kri', 'issues', 'vendors'])),
});
export const dashboardOverviewSchema: z.ZodType<DashboardOverview> = passthroughObject({
    summary: dashboardSummarySchema,
    department_metrics: z.array(departmentMetricsSchema),
    gross_distribution: riskDistributionSchema,
    net_distribution: riskDistributionSchema,
    control_trends: z.array(controlTrendSchema),
    risk_trends: z.array(riskTrendPointSchema),
    kri_breach_trends: z.array(kriBreachTrendPointSchema),
    issue_summary: issueDashboardSummarySchema.nullable().optional(),
    issue_aging: issueAgingResponseSchema.nullable().optional(),
    issue_severity: issueSeverityBreakdownResponseSchema.nullable().optional(),
    generated_at: z.string(),
    capabilities: dashboardOverviewCapabilitiesSchema.nullable().optional(),
    filter_scope: dashboardFilterScopeSchema,
});

export const dashboardRiskByCellItemSchema: z.ZodType<DashboardRiskByCellItem> = passthroughObject({
    id: z.number(),
    risk_id_code: z.string(),
    name: z.string(),
    description: z.string(),
    gross_score: z.number().optional(),
    net_score: z.number(),
    department_name: z.string(),
    owner_name: z.string().optional(),
});
export const dashboardRiskByCellItemArraySchema = z.array(dashboardRiskByCellItemSchema);

const dashboardMetricChangeSchema: z.ZodType<DashboardMetricChange> = passthroughObject({
    absolute: z.number().nullable(),
    percentage: z.number().nullable(),
    direction: z.enum(['up', 'down', 'same', 'unknown']),
    reason: z.enum([
        'baseline_zero',
        'different_definition',
        'incomparable_source',
        'missing_definition',
        'missing_observation',
        'unequal_window',
    ]).optional(),
    note: z.string().optional(),
});
const dashboardMetricSourceSchema = z.enum(['live', 'stored', 'missing']);
const dashboardMetricObservationSideSchema = passthroughObject({
    source: dashboardMetricSourceSchema,
    start: z.string().optional(),
    end: z.string().optional(),
    observed_at: z.string().nullable().optional(),
    definition_id: z.string().optional(),
});
export const dashboardQuarterlyComparisonSchema: z.ZodType<DashboardQuarterlyComparison> =
    passthroughObject({
        this_quarter: numberRecordSchema,
        last_quarter: numberRecordSchema,
        changes: z.record(z.string(), dashboardMetricChangeSchema),
        period: passthroughObject({
            this_start: z.string(),
            this_end: z.string(),
            last_start: z.string(),
            last_end: z.string(),
            window_type: z.enum(['equal_elapsed', 'complete_quarters']),
        }),
        metric_observations: z.record(z.string(), passthroughObject({
            metric_type: z.enum(['flow', 'stock']),
            current: dashboardMetricObservationSideSchema,
            compare: dashboardMetricObservationSideSchema,
        })),
        snapshot_info: passthroughObject({
            current_quarter: z.string(),
            last_quarter: z.string(),
            last_quarter_snapshot_available: z.boolean(),
            current_quarter_snapshot_available: z.boolean().optional(),
            missing_snapshot_quarters: z.array(z.string()).optional(),
            snapshot_sources: passthroughObject({
                current: dashboardMetricSourceSchema,
                compare: dashboardMetricSourceSchema,
            }).optional(),
            missing_snapshot_metrics: passthroughObject({
                current: z.array(z.string()),
                compare: z.array(z.string()),
            }).optional(),
            period_metrics: z.array(z.string()),
            snapshot_metrics: z.array(z.string()),
        }).optional(),
    });

export const dashboardCommitteeSummarySchema: z.ZodType<DashboardCommitteeSummary> =
    passthroughObject({
        critical_risks: z.array(
            passthroughObject({
                id: z.number(),
                risk_id_code: z.string(),
                name: z.string(),
                process: z.string(),
                description: z.string(),
                net_score: z.number(),
                is_priority: z.boolean(),
                owner_name: z.string(),
                department_name: z.string(),
            }),
        ),
        critical_risks_total: z.number(),
        recent_activity: z.array(
            passthroughObject({
                id: z.number(),
                action: z.string(),
                entity_type: z.string(),
                entity_name: z.string(),
                description: z.string(),
                created_at: z.string(),
            }),
        ),
        department_exposure: z.array(
            passthroughObject({
                id: z.number(),
                name: z.string(),
                total_exposure: z.number(),
                risk_count: z.number(),
            }),
        ),
        critical_vendors: z.array(
            passthroughObject({
                id: z.number(),
                name: z.string(),
                process: z.string(),
                subprocess: z.string().nullable().optional(),
                risk_score_1_5: z.number(),
                supports_important_core_insurance_function: z.boolean(),
                dora_relevant: z.boolean(),
                is_significant_vendor: z.boolean(),
                outsourcing_owner_name: z.string(),
                department_name: z.string(),
            }),
        ).optional().default([]),
        critical_vendors_total: z.number().nullable(),
        can_view_vendors: z.boolean(),
    });
