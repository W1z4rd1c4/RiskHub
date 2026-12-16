import type { MouseEvent } from 'react';
import { Calendar } from 'lucide-react';

import { PendingChangeBadge } from '@/components/approvals/PendingChangeBadge';
import type { Column } from '@/components/tables';
import { RowRestoreButton } from '@/components/tables/RowRestoreButton';
import { Badge } from '@/components/ui/badge';
import { pendingChangeKind, resolveCapabilityFlag } from '@/lib/capabilities';
import { getControlMonitoringMeta } from '@/lib/monitoringStatus';
import { cn } from '@/lib/utils';
import type { ControlSummary } from '@/types/control';

import { formatControlFrequency, getControlRiskLevelColor } from './controlsPagePresentation';

type TranslateFn = (key: string, options?: Record<string, unknown>) => string;

interface BuildControlColumnsOptions {
    onRestore: (controlId: number, event: MouseEvent) => void | Promise<void>;
    translate: TranslateFn;
}

export function buildControlColumns({
    onRestore,
    translate,
}: BuildControlColumnsOptions): Column<ControlSummary>[] {
    const canRestore = (control: ControlSummary) => Boolean(control.is_archived && resolveCapabilityFlag(control.capabilities, 'can_restore'));
    return [
        {
            key: 'name',
            identity: true,
            label: translate('columns.name'),
            sortable: true,
            render: (control, _index, nameLink) => (
                <div className="flex items-center gap-2">
                    <span className="text-sm font-bold text-foreground">{nameLink ?? control.name}</span>
                    {pendingChangeKind(control.capabilities) ? (
                        <PendingChangeBadge data-testid={`control-pending-${control.id}`} />
                    ) : null}
                </div>
            ),
        },
        {
            key: 'department',
            label: translate('columns.department'),
            sortable: true,
            render: (control) => (
                <span className="text-xs font-medium text-muted-foreground">
                    {control.department_name || translate('common:fallbacks.unassigned')}
                </span>
            ),
        },
        {
            key: 'frequency',
            label: translate('columns.frequency'),
            sortable: true,
            render: (control) => (
                <div className="flex items-center gap-2 text-xs text-muted-foreground">
                    <Calendar className="h-3 w-3 text-accent-text" aria-hidden="true" />
                    {formatControlFrequency(control.frequency, (key, fallback) => translate(key, { defaultValue: fallback }))}
                </div>
            ),
        },
        {
            key: 'risk_level',
            label: translate('columns.risk_level'),
            sortable: true,
            className: 'text-center',
            render: (control) => (
                <div className="flex justify-center">
                    <Badge className={cn('tabular-nums', getControlRiskLevelColor(control.risk_level))}>
                        {translate('columns.risk_level_value', { level: control.risk_level })}
                    </Badge>
                </div>
            ),
        },
        {
            key: 'status',
            label: translate('columns.status'),
            sortable: true,
            render: (control) => {
                const monitoring = getControlMonitoringMeta(control.monitoring_status);
                const MonitoringIcon = monitoring.icon;
                return (
                    <div className="flex items-center gap-2 flex-wrap">
                        <Badge size="sm" shape="rounded" icon={MonitoringIcon} className={monitoring.badgeClassName}>
                            {translate(monitoring.labelKey)}
                        </Badge>
                        {control.is_archived ? (
                            <Badge size="sm" shape="rounded" tone="neutral">
                                {translate('status.archived')}
                            </Badge>
                        ) : null}
                    </div>
                );
            },
        },
        {
            key: 'actions',
            label: '',
            actionAvailable: canRestore,
            render: (control) => (
                <div className="text-right flex items-center justify-end gap-2">
                    {canRestore(control) ? (
                        <RowRestoreButton
                            itemName={control.name}
                            onClick={(event) => onRestore(control.id, event)}
                            data-testid={`control-unarchive-${control.id}`}
                        />
                    ) : null}
                </div>
            ),
        },
    ];
}
