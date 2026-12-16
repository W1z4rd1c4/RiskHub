import { Badge } from '@/components/ui/badge';
import { PendingChangeBadge } from '@/components/approvals/PendingChangeBadge';
import { IssueSeverityBadge, IssueStatusBadge } from '@/components/issues/IssueBadges';
import type { Column } from '@/components/tables';
import type { FormatApi, SafeTFunction } from '@/i18n/hooks';
import { resolveCapabilityFlag } from '@/lib/capabilities';
import type { IssueSummary } from '@/types/issue';

export function buildIssueColumns({
    format,
    t,
    now = Date.now(),
}: {
    format: Pick<FormatApi, 'dateTime' | 'relative'>;
    now?: number;
    t: SafeTFunction;
}): Column<IssueSummary>[] {
    const formatDateTime = (value: string | null) => format.dateTime(value) || t('common:fallbacks.not_set');
    return [
        {
            key: 'title',
            identity: true,
            label: t('issues:columns.issue'),
            sortable: true,
            render: (issue, _index, nameLink) => <div className="space-y-1">
                <p className="text-sm font-semibold text-foreground">{nameLink ?? issue.title}</p>
                <div className="flex flex-wrap items-center gap-2">
                    <IssueStatusBadge status={issue.status} size="sm" />
                    <IssueSeverityBadge severity={issue.severity} size="sm" />
                    {/* PG-29: an exception request waiting for approval. */}
                    {resolveCapabilityFlag(issue.capabilities, 'has_pending_exception_request')
                        ? <PendingChangeBadge data-testid={`issue-pending-${issue.id}`} />
                        : null}
                </div>
            </div>,
        },
        {
            key: 'department_name',
            label: t('issues:columns.department'),
            // PG-42: sortable like the peer registers (backend sorts by Department name).
            sortable: true,
            render: (issue) => <span className="text-sm text-foreground">{issue.department_name || t('common:fallbacks.unknown_department')}</span>,
        },
        {
            key: 'owner_user_name',
            label: t('issues:columns.owner'),
            sortable: true,
            render: (issue) => <span className="text-sm text-foreground">{issue.owner_user_name || t('common:fallbacks.unassigned')}</span>,
        },
        {
            key: 'source_type',
            label: t('issues:columns.source'),
            render: (issue) => <span className="text-sm text-foreground">
                {issue.source_display || t(`issues:source.${issue.source_type}`, t('common:fallbacks.unknown'))}
            </span>,
        },
        {
            key: 'due_at',
            label: t('issues:columns.due'),
            sortable: true,
            render: (issue) => {
                const due = issue.due_at ? Date.parse(issue.due_at) : NaN;
                if (!issue.due_at || !Number.isFinite(due)) return t('common:fallbacks.not_set');
                // Mirrors the register's overdue filter. Active exceptions have a separate filter.
                const open = issue.status !== 'closed';
                return (
                    <div className="flex flex-col items-start gap-1">
                        <time dateTime={issue.due_at} className="text-sm text-foreground">{formatDateTime(issue.due_at)}</time>
                        {open && due < now ? <Badge tone="danger">{t('issues:overdue')}</Badge> : null}
                        {open ? <span className="text-xs text-muted-foreground">{format.relative(issue.due_at)}</span> : null}
                        {open && resolveCapabilityFlag(issue.capabilities, 'has_active_exception')
                            ? <Badge tone="warning">{t('issues:active_exception')}</Badge>
                            : null}
                    </div>
                );
            },
        },
        {
            key: 'opened_at',
            label: t('issues:columns.opened'),
            sortable: true,
            render: (issue) => <span className="text-sm text-foreground">{formatDateTime(issue.opened_at)}</span>,
        },
    ];
}
