import { ClipboardList } from 'lucide-react';
import { Link } from 'react-router-dom';

import { CategoryBreakdownCharts } from '@/components/dashboard/CategoryBreakdownCharts';
import { IssueAgingChart } from '@/components/dashboard/IssueAgingChart';
import { IssuesSummaryCard } from '@/components/dashboard/IssuesSummaryCard';
import { OpenIssuesBySeverityChart } from '@/components/dashboard/OpenIssuesBySeverityChart';
import { SeverityBadge } from '@/components/ui/badge';
import { Card, cardClassName, CardHeader } from '@/components/ui/card';
import { useFormat } from '@/i18n/hooks';
import { cn } from '@/lib/utils';
import type {
    DashboardOverview,
    DashboardSummary,
} from '@/types/dashboard';

import type { DashboardDrillthrough, DashboardStat } from './dashboardStats';

interface DashboardSummarySectionsProps {
    issueLinks: DashboardDrillthrough['issues'];
    canReadIssues: boolean;
    categoryAnalyticsTitle: string;
    issueAging: DashboardOverview['issue_aging'];
    issueAgingTitle: string;
    issueSeverity: DashboardOverview['issue_severity'];
    issueSeverityTitle: string;
    issueSummary: DashboardOverview['issue_summary'];
    stats: DashboardStat[];
    summary: DashboardSummary | null;
}

/** Keep the 11rem card minimum and balance rows using the available content width. */
function statGridColumns(count: number) {
    // At 68rem, six cards leave 2rem for five gutters. Restore the full gap at 70rem.
    if (count === 6) return 'grid-cols-2 @min-[36rem]:grid-cols-3 @min-[68rem]:grid-cols-6 @min-[68rem]:gap-x-1.5 @min-[70rem]:gap-x-3';
    if (count === 5) return 'grid-cols-6 @max-[58rem]:[&>*]:col-span-2 @max-[58rem]:[&>*:nth-child(n+4)]:col-span-3 @min-[58rem]:grid-cols-5';
    if (count === 4) return 'grid-cols-2 @min-[47rem]:grid-cols-4';
    return 'grid-cols-3';
}
/** #183.7: the Issues summary side column (17–20rem) beside the issue chart pair from `xl`. */
const ISSUES_ROW_CLASS = 'grid gap-6 xl:grid-cols-[minmax(17rem,20rem)_minmax(0,1fr)]';
/** Two chart cards sharing a header track and a plot track (no row gap: CardHeader keeps its margin). */
const ISSUE_CHART_PAIR_CLASS = 'grid min-w-0 grid-cols-2 grid-rows-[auto_1fr] gap-x-6';
const ISSUE_CHART_CELL_CLASS = 'row-span-2 grid min-w-0 grid-rows-subgrid';

function StatCard({ stat }: { stat: DashboardStat }) {
    const format = useFormat();
    const content = (
        <>
            <div className="mb-2 flex flex-wrap items-center justify-between gap-1">
                <div className={cn(stat.bg, 'rounded-lg p-2')}>
                    <stat.icon aria-hidden="true" className={cn('size-4', stat.color)} />
                </div>
                {/* D1: a severity-coloured value always carries its band label. */}
                {stat.band && stat.context ? <SeverityBadge band={stat.band} label={stat.context} size="sm" /> : null}
            </div>
            <div>
                <p className="mb-1 text-sm font-bold text-muted-foreground">{stat.title}</p>
                <p className="font-heading text-3xl font-bold tabular-nums tracking-tight text-foreground">{format.number(stat.value)}</p>
            </div>
        </>
    );
    const className = cn(cardClassName({ interactive: true, padding: 'compact' }), 'group flex flex-col justify-between text-left focus-ring');
    if (stat.unavailableReason) return <Card padding="compact" aria-disabled="true" className="flex flex-col justify-between text-left">{content}<p className="mt-3 text-sm text-muted-foreground">{stat.unavailableReason}</p></Card>;
    if (stat.path.startsWith('#')) {
        return <a href={stat.path} className={className} onClick={() => document.getElementById(stat.path.slice(1))?.focus()}>{content}</a>;
    }
    return <Link to={stat.path} className={className}>{content}</Link>;
}

export function DashboardSummarySections({
    issueLinks,
    canReadIssues,
    categoryAnalyticsTitle,
    issueAging,
    issueAgingTitle,
    issueSeverity,
    issueSeverityTitle,
    issueSummary,
    stats,
    summary,
}: DashboardSummarySectionsProps) {
    return (
        <>
            <div className="@container">
                <div className={cn('grid gap-3', statGridColumns(stats.length))} data-testid="dashboard-stat-grid">
                    {stats.map((stat) => (
                        <StatCard key={stat.title} stat={stat} />
                    ))}
                </div>
            </div>

            {canReadIssues && issueSummary && issueAging && issueSeverity ? (
                // #183.7: the summary is the side column beside the two issue charts from `xl`; at
                // 1024–1279px three `lg` thirds (~13rem) clipped the EN/CS labels, so the summary
                // stacks above one deliberate two-up chart row instead.
                <div className={ISSUES_ROW_CLASS} data-testid="dashboard-issues-row">
                    <div className="h-full min-w-0" data-testid="dashboard-issues-summary">
                        <IssuesSummaryCard issueSummary={issueSummary} links={issueLinks} />
                    </div>

                    {/* #190 c3: the two charts are one comparable pair. A shared header row (subgrid)
                        keeps both plots on one top edge when a longer (CS) title wraps. */}
                    <div className={ISSUE_CHART_PAIR_CLASS}>
                        <div className={ISSUE_CHART_CELL_CLASS} data-testid="dashboard-issue-aging-card">
                            <Card as="section" className={ISSUE_CHART_CELL_CLASS}>
                                <CardHeader title={issueAgingTitle} />
                                <IssueAgingChart buckets={issueAging.buckets} />
                            </Card>
                        </div>

                        <div className={ISSUE_CHART_CELL_CLASS} data-testid="dashboard-issue-severity-card">
                            <Card as="section" className={ISSUE_CHART_CELL_CLASS}>
                                <CardHeader title={issueSeverityTitle} />
                                <OpenIssuesBySeverityChart items={issueSeverity.items} />
                            </Card>
                        </div>
                    </div>
                </div>
            ) : null}

            {summary && summary.controls_by_status && Object.keys(summary.controls_by_status).length > 0 ? (
                <Card as="section">
                    <CardHeader title={categoryAnalyticsTitle} icon={ClipboardList} />
                    <CategoryBreakdownCharts
                        controlsByStatus={summary.controls_by_status}
                        controlsByForm={summary.controls_by_form}
                        controlsByFrequency={summary.controls_by_frequency}
                    />
                </Card>
            ) : null}
        </>
    );
}
