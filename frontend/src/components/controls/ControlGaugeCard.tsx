import { Badge } from '@/components/ui/badge';
import { MetricGaugeSvg } from '@/components/ui/MetricGaugeSvg';
import { RelatedRecordSummary, type RelatedRecordMetadataItem } from '@/components/ui/related-record-summary';
import { useTranslation } from '@/i18n/hooks';
import { getControlEffectivenessMeta, getControlMonitoringMeta } from '@/lib/monitoringStatus';
import { formatControlFrequency } from '@/pages/controls/controlsPagePresentation';
import type { ControlMonitoringStatus } from '@/types/control';
import type { ControlEffectiveness } from '@/types/risk';

const MAX_RISK_LEVEL = 5;

/** The control fields a linked-control summary shows (Risk → Controls, Vendor → Controls). */
export interface ControlGaugeCardControl {
    name?: string | null;
    frequency?: string | null;
    risk_level?: number | null;
    monitoring_status?: ControlMonitoringStatus | null;
}

interface ControlGaugeCardProps {
    control: ControlGaugeCardControl | undefined;
    /** Effectiveness of the link (Risk → Controls). */
    effectiveness?: ControlEffectiveness;
    /** Link notes (Risk → Controls). */
    notes?: string | null;
    /**
     * Owning department (Vendor → Controls). `undefined` omits the row; `null`
     * shows the not-available fallback.
     */
    department?: string | null;
    /** Lifecycle group of the card: `draft` and `archived` state their status on the card (GAP-D-14). */
    lifecycle?: 'draft' | 'archived';
    titleAs?: 'h3' | 'h4';
    onClick?: () => void;
}

/**
 * A linked control as a compact `RelatedRecordSummary` (#188): the canonical
 * backend-derived `monitoring_status` and lifecycle as status badges, frequency /
 * effectiveness / department as metadata, and the risk-level gauge as the body.
 * The title is the card's one action (it opens the control).
 */
export function ControlGaugeCard({
    control,
    effectiveness,
    notes,
    department,
    lifecycle,
    titleAs,
    onClick,
}: ControlGaugeCardProps) {
    const { t } = useTranslation(['controls', 'common']);
    const monitoring = getControlMonitoringMeta(control?.monitoring_status);
    // PG-03: translated frequency (no raw enum).
    const frequency = control?.frequency
        ? formatControlFrequency(control.frequency, (key, fallback) => t(key, { defaultValue: fallback }))
        : '—';
    const riskLevel = control?.risk_level || 0;
    const valuePct = Math.max(0, Math.min(100, (riskLevel / MAX_RISK_LEVEL) * 100));

    const metadata: RelatedRecordMetadataItem[] = [
        { id: 'frequency', label: t('common:labels.frequency'), value: frequency },
    ];
    if (effectiveness) {
        const meta = getControlEffectivenessMeta(effectiveness);
        metadata.push({
            id: 'effectiveness',
            label: t('form.labels.effectiveness', { ns: 'controls' }),
            value: <Badge tone={meta.tone}>{meta.labelKey ? t(meta.labelKey) : effectiveness}</Badge>,
        });
    }
    if (department !== undefined) {
        metadata.push({
            id: 'department',
            label: t('common:labels.department'),
            value: department || t('common:fallbacks.not_available'),
        });
    }

    return (
        <RelatedRecordSummary
            kind={t('detail.control_badge', { ns: 'controls' })}
            title={control?.name || t('common:fallbacks.unknown_control')}
            titleAs={titleAs}
            archivedLabel={lifecycle === 'archived' ? t('controls:status.archived') : undefined}
            statuses={(
                <>
                    {lifecycle === 'draft' ? <Badge tone="warning">{t('controls:status.draft')}</Badge> : null}
                    <Badge tone={monitoring.tone} icon={monitoring.icon}>{t(monitoring.labelKey)}</Badge>
                </>
            )}
            metadata={metadata}
            action={onClick ? { onActivate: onClick } : undefined}
        >
            <div className="space-y-3">
                <div className="flex items-baseline gap-2 text-2xl font-bold tabular-nums text-foreground">
                    {riskLevel}
                    <span className="text-xs font-bold text-muted-foreground">/ {MAX_RISK_LEVEL}</span>
                </div>
                <MetricGaugeSvg
                    valuePct={valuePct}
                    pointerClassName={`${monitoring.gaugeToneClassName} fill-current`}
                    zones={[{ startPct: 0, endPct: valuePct, className: monitoring.gaugeZoneClassName }]}
                />
                <div className="flex justify-between text-xs font-medium text-muted-foreground">
                    <span>{t('detail.level_min', { ns: 'controls' })}</span>
                    <span>{t('detail.level_max', { ns: 'controls' })}</span>
                </div>
                {notes ? (
                    <p className="border-t border-border pt-2 text-xs font-medium italic text-muted-foreground [overflow-wrap:anywhere]">
                        {t('common:labels.quoted', { text: notes })}
                    </p>
                ) : null}
            </div>
        </RelatedRecordSummary>
    );
}
