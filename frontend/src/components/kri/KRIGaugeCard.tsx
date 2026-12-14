import type { KeyRiskIndicator, KRIMonitoringFields } from '@/types/kri';
import { Badge } from '@/components/ui/badge';
import { MetricGaugeSvg } from '@/components/ui/MetricGaugeSvg';
import { RelatedRecordSummary } from '@/components/ui/related-record-summary';
import { useFormat, useTranslation } from '@/i18n/hooks';
import { formatKriUnit } from '@/lib/kriUnits';
import { getKriMonitoringMeta } from '@/lib/monitoringStatus';

export type KRIGaugeCardKri = Pick<
    KeyRiskIndicator,
    'metric_name' | 'current_value' | 'lower_limit' | 'upper_limit' | 'unit'
> &
    KRIMonitoringFields;

interface KRIGaugeCardProps {
    kri: KRIGaugeCardKri;
    onClick?: () => void;
    isOverdue?: boolean;
    daysOverdue?: number;
    /** Card of an archived group: states the archived status (GAP-D-14). */
    archived?: boolean;
    titleAs?: 'h3' | 'h4';
}

/**
 * A linked KRI as a compact `RelatedRecordSummary` (#188): monitoring and
 * timeliness as status badges, the current value and limit gauge as the body;
 * the metric name is the card's one action.
 */
export function KRIGaugeCard({ kri, onClick, isOverdue, daysOverdue, archived = false, titleAs }: KRIGaugeCardProps) {
    const { t } = useTranslation(['kris', 'common']);
    const format = useFormat();
    const {
        metric_name,
        current_value,
        lower_limit,
        upper_limit,
        unit,
    } = kri;
    const monitoring = getKriMonitoringMeta(kri.monitoring_status);
    const MonitoringIcon = monitoring.icon;
    const resolvedDaysOverdue = kri.days_overdue ?? daysOverdue ?? 0;
    const showDaysOverdue = kri.monitoring_status === 'not_submitted' || isOverdue;

    // Calculate position on 0-100 scale for visual gauge
    // We add some padding to the range to show context
    const range = upper_limit - lower_limit;
    const padding = range * 0.2;
    const displayMin = lower_limit - padding;
    const displayMax = upper_limit + padding;
    const displayRange = displayMax - displayMin;

    const calculatePercent = (val: number) => {
        const pct = ((val - displayMin) / displayRange) * 100;
        return Math.max(0, Math.min(100, pct));
    };

    // Format numbers with locale-aware separators and limited decimals
    const formatNumber = (val: number): string => {
        return format.metric(val);
    };

    const valuePct = calculatePercent(current_value);
    const lowerPct = calculatePercent(lower_limit);
    const upperPct = calculatePercent(upper_limit);
    const pointerToneClass = `${monitoring.gaugeToneClassName} fill-current`;

    return (
        <RelatedRecordSummary
            kind={t('overview.metric_detail', { ns: 'kris' })}
            title={metric_name}
            titleAs={titleAs}
            archivedLabel={archived ? t('kris:filters.archived') : undefined}
            statuses={(
                <>
                    <Badge tone={monitoring.tone} icon={MonitoringIcon}>{t(monitoring.labelKey)}</Badge>
                    {showDaysOverdue && (
                        <Badge tone="warning" icon={MonitoringIcon}>
                            {resolvedDaysOverdue > 0
                                ? t('overdue.days_overdue', { ns: 'kris', count: resolvedDaysOverdue })
                                : t('monitoring.not_submitted', { ns: 'kris' })}
                        </Badge>
                    )}
                </>
            )}
            action={onClick ? { onActivate: onClick } : undefined}
        >
            <div className="space-y-3">
                <div className="flex items-baseline gap-2 text-2xl font-bold tabular-nums text-foreground">
                    {formatNumber(current_value)}
                    <span className="text-xs text-muted-foreground font-bold">{formatKriUnit(unit, t, current_value)}</span>
                </div>

                <MetricGaugeSvg
                    valuePct={valuePct}
                    pointerClassName={pointerToneClass}
                    zones={[{ startPct: lowerPct, endPct: upperPct, className: monitoring.gaugeZoneClassName }]}
                    markers={[
                        {
                            positionPct: lowerPct,
                            title: t('overview.lower_limit', { ns: 'kris', value: formatNumber(lower_limit) }),
                        },
                        {
                            positionPct: upperPct,
                            title: t('overview.upper_limit', { ns: 'kris', value: formatNumber(upper_limit) }),
                        },
                    ]}
                />

                <div className="flex justify-between gap-3 text-xs font-medium text-muted-foreground">
                    <span>{t('overview.min_value', { ns: 'kris', value: formatNumber(lower_limit), unit: formatKriUnit(unit, t, lower_limit) })}</span>
                    <span>{t('overview.max_value', { ns: 'kris', value: formatNumber(upper_limit), unit: formatKriUnit(unit, t, upper_limit) })}</span>
                </div>
            </div>
        </RelatedRecordSummary>
    );
}
