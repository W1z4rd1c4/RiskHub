import { motion } from 'framer-motion';
import { Target, Calendar, User, Shield, ExternalLink } from 'lucide-react';
import { Link } from 'react-router-dom';
import { CardHeader } from '@/components/ui/card';
import { MetricGaugeSvg } from '@/components/ui/MetricGaugeSvg';
import type { KeyRiskIndicator } from '@/types/kri';
import type { Risk } from '@/types/risk';
import { useFormat, useTranslation } from '@/i18n/hooks';
import { LoadingState } from '@/components/ui/state';
import { formatKriUnit, formatKriUnitName } from '@/lib/kriUnits';
import { getKriMonitoringMeta } from '@/lib/monitoringStatus';
import { TableErrorState } from '@/components/tables/tableError/TableErrorState';
import { DetailSectionStack } from '@/pages/detail/DetailSection';
import type { CollectionOutcome } from '@/pages/shared/collectionPageState';

interface KRIDetailOverviewTabProps {
    kri: KeyRiskIndicator;
    linkedRisk: Risk | null;
    linkedRiskOutcome: CollectionOutcome;
    onRetryLinkedRisk: () => void;
    dueDate: Date | null;
    formatNumber: (val: number) => string;
}

export function KRIDetailOverviewTab({
    kri,
    linkedRisk,
    linkedRiskOutcome,
    onRetryLinkedRisk,
    dueDate,
    formatNumber,
}: KRIDetailOverviewTabProps) {
    const { t } = useTranslation(['kris', 'common', 'risks']);
    const format = useFormat();
    const monitoring = getKriMonitoringMeta(kri.monitoring_status);
    const gaugeMin = Math.min(kri.lower_limit, kri.current_value);
    const gaugeMax = Math.max(kri.upper_limit, kri.current_value, gaugeMin + 1);
    const gaugeRange = gaugeMax - gaugeMin || 1;
    const toPct = (value: number) => ((value - gaugeMin) / gaugeRange) * 100;
    const lowerPct = Math.max(0, Math.min(100, toPct(kri.lower_limit)));
    const upperPct = Math.max(lowerPct, Math.min(100, toPct(kri.upper_limit)));
    const valuePct = Math.max(0, Math.min(100, toPct(kri.current_value)));
    const pointerToneClass = `${monitoring.gaugeToneClassName} fill-current`;

    return (
        <DetailSectionStack testId="kri-overview-sections">
            <div className="grid gap-6 lg:grid-cols-3">
                {/* Current Value Card */}
                <motion.div
                    initial={{ opacity: 1, y: 20 }}
                    animate={{ opacity: 1, y: 0 }}
                    className="glass-card lg:col-span-2"
                >
                    <CardHeader icon={Target} title={t('fields.current_value', { ns: 'kris' })} className="mb-6" />
                    <div className="text-center py-8">
                        {/* GAP-D-03: translated unit suffix that agrees with the value. */}
                        <p className={`font-heading text-5xl font-bold tabular-nums mb-2 ${monitoring.textClassName}`}>
                            {formatNumber(kri.current_value)}
                            <span className="text-lg text-muted-foreground ml-2 font-bold">{formatKriUnit(kri.unit, t, kri.current_value)}</span>
                        </p>
                        <p className="text-sm text-muted-foreground">
                            {t('overview.limits_range', {
                                ns: 'kris',
                                lower: formatNumber(kri.lower_limit),
                                upper: formatNumber(kri.upper_limit),
                                unit: formatKriUnit(kri.unit, t, kri.upper_limit),
                            })}
                        </p>
                    </div>

                    {/* Visual Gauge */}
                    <MetricGaugeSvg
                        className="mt-6"
                        valuePct={valuePct}
                        pointerClassName={pointerToneClass}
                        zones={[{ startPct: lowerPct, endPct: upperPct, className: 'text-success/20' }]}
                    />
                </motion.div>

                {/* Reporting Info Card */}
                <motion.div
                    initial={{ opacity: 1, y: 20 }}
                    animate={{ opacity: 1, y: 0 }}
                    className="glass-card"
                >
                    <CardHeader icon={Calendar} title={t('overview.reporting', { ns: 'kris' })} />
                    <div className="space-y-3">
                        <div className="flex items-center justify-between py-2 border-b border-border">
                            <span className="text-xs text-muted-foreground">{t('common:labels.frequency')}</span>
                            <span className="text-sm font-bold text-foreground">{kri.frequency ? t(`frequencies.${kri.frequency}`, { ns: 'kris' }) : t('frequencies.quarterly', { ns: 'kris' })}</span>
                        </div>
                        <div className="flex items-center justify-between py-2 border-b border-border">
                            <span className="text-xs text-muted-foreground flex items-center gap-1"><User aria-hidden="true" className="h-3 w-3" /> {t('common:labels.owner')}</span>
                            <span className="text-sm font-bold text-foreground">{kri.reporting_owner_name || linkedRisk?.owner?.name || '—'}</span>
                        </div>
                        {kri.last_period_end && (
                            <div className="flex items-center justify-between py-2 border-b border-border">
                                <span className="text-xs text-muted-foreground">{t('overview.last_period_end', { ns: 'kris' })}</span>
                                <span className="text-sm font-bold text-foreground">{format.date(kri.last_period_end)}</span>
                            </div>
                        )}
                        {dueDate && (
                            <div className="flex items-center justify-between py-2">
                                <span className="text-xs text-muted-foreground">{t('overview.due_date', { ns: 'kris' })}</span>
                                <span className={`text-sm font-bold ${kri.monitoring_status === 'not_submitted' ? 'text-warning-text' : 'text-foreground'}`}>
                                    {format.date(dueDate)}
                                </span>
                            </div>
                        )}
                    </div>
                </motion.div>
            </div>

            {/* Linked Risk Card */}
            <motion.div
                initial={{ opacity: 1, y: 20 }}
                animate={{ opacity: 1, y: 0 }}
                className="glass-card"
            >
                <CardHeader icon={Shield} title={t('fields.linked_risk', { ns: 'kris' })} className="mb-8" />

                {linkedRiskOutcome.kind === 'initial-loading' ? (
                    <LoadingState />
                ) : linkedRiskOutcome.kind === 'fatal-error' || linkedRiskOutcome.kind === 'denied' ? (
                    <TableErrorState
                        testId="kri-linked-risk-load-state"
                        message={t('common:errors.load_failed')}
                        onRetry={linkedRiskOutcome.kind === 'fatal-error' ? onRetryLinkedRisk : undefined}
                        isRetrying={linkedRiskOutcome.kind === 'fatal-error' && linkedRiskOutcome.isRetrying}
                    />
                ) : linkedRisk ? (
                    <>
                    {linkedRiskOutcome.kind === 'stale-with-error' ? (
                        <TableErrorState
                            variant="banner"
                            testId="kri-linked-risk-load-state"
                            message={t('common:detail_load.stale_description')}
                            onRetry={onRetryLinkedRisk}
                            isRetrying={linkedRiskOutcome.isRetrying}
                            className="mb-4"
                        />
                    ) : null}
                    <Link
                        to={`/risks/${linkedRisk.id}`}
                        className="relative block w-full overflow-hidden cursor-pointer rounded-2xl border border-border bg-tint/[0.03] p-8 text-left hover:bg-tint/5 hover:border-accent/20 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring transition-colors duration-500 group"
                    >
                        {/* Decorative elements */}
                        <div className="absolute top-0 right-0 w-64 h-64 bg-accent/5 blur-3xl rounded-full -mr-32 -mt-32 pointer-events-none group-hover:bg-accent/10 transition-colors duration-500" />

                        <div className="relative grid gap-12 lg:grid-cols-[1.5fr_1fr]">
                            <div className="space-y-8">
                                <div>
                                    <span className="text-eyebrow block mb-3">{t('common:labels.risk_name')}</span>
                                    <h3 className="text-xl font-bold text-foreground group-hover:text-accent-text transition-colors duration-500 leading-tight">
                                        {linkedRisk.name}
                                    </h3>
                                    <p className="text-sm text-muted-foreground mt-1">{linkedRisk.process}</p>
                                </div>

                                <div>
                                    <span className="text-eyebrow block mb-3">{t('common:labels.description')}</span>
                                    <p className="text-sm text-muted-foreground font-medium leading-relaxed max-w-2xl">
                                        {linkedRisk.description}
                                    </p>
                                </div>
                            </div>

                            <div className="space-y-8 lg:border-l lg:border-border lg:pl-12">
                                <div className="grid grid-cols-2 lg:grid-cols-1 gap-8">
                                    <div>
                                        <span className="text-eyebrow block mb-3">{t('common:labels.department')}</span>
                                        <div className="flex items-center gap-3">
                                            <div className="w-8 h-8 rounded-lg bg-tint/5 border border-border flex items-center justify-center">
                                                <Target aria-hidden="true" className="h-4 w-4 text-success-text" />
                                            </div>
                                            <span className="text-sm font-bold text-foreground">{linkedRisk.department?.name || t('overview.central_systems', { ns: 'kris' })}</span>
                                        </div>
                                    </div>

                                    <div>
                                        <span className="text-eyebrow block mb-3">{t('risks:fields.owner')}</span>
                                        <div className="flex items-center gap-3">
                                            <div className="w-8 h-8 rounded-lg bg-tint/5 border border-border flex items-center justify-center">
                                                <User aria-hidden="true" className="h-4 w-4 text-accent-text" />
                                            </div>
                                            <div>
                                                <p className="text-sm font-bold text-foreground leading-none">{linkedRisk.owner?.name || t('common:fallbacks.unassigned')}</p>
                                                {linkedRisk.owner?.email && <p className="text-xs text-muted-foreground mt-1">{linkedRisk.owner.email}</p>}
                                            </div>
                                        </div>
                                    </div>
                                </div>

                                <div className="pt-8 border-t border-border">
                                    {/* #191: essential action copy is always visible; hover/focus only underline it. */}
                                    <div data-testid="kri-linked-risk-action" className="flex items-center gap-2 text-sm font-semibold text-accent-text group-hover:underline group-focus-visible:underline">
                                        {t('overview.view_complete_risk_analysis', { ns: 'kris' })}
                                        <ExternalLink aria-hidden="true" className="h-3.5 w-3.5" />
                                    </div>
                                </div>
                            </div>
                        </div>
                    </Link>
                    </>
                ) : (
                    <div className="p-12 text-center bg-tint/5 rounded-2xl border border-dashed border-border">
                        <span className="text-sm text-muted-foreground italic">{t('common:empty.no_risk_info')}</span>
                    </div>
                )}
            </motion.div>

            {/* Metadata */}
            <motion.div
                initial={{ opacity: 1, y: 20 }}
                animate={{ opacity: 1, y: 0 }}
                className="glass-card"
            >
                <CardHeader title={t('overview.metadata', { ns: 'kris' })} />
                <dl className="grid grid-cols-2 md:grid-cols-3 gap-4">
                    <div>
                        <dt className="text-eyebrow">{t('fields.unit', { ns: 'kris' })}</dt>
                        <dd className="text-sm font-bold text-foreground">{formatKriUnitName(kri.unit, t) || '—'}</dd>
                    </div>
                    <div>
                        <dt className="text-eyebrow">{t('overview.last_updated', { ns: 'kris' })}</dt>
                        <dd className="text-sm font-bold text-foreground">{kri.last_updated ? format.date(kri.last_updated) : '—'}</dd>
                    </div>
                    <div>
                        <dt className="text-eyebrow">{t('common:labels.status')}</dt>
                        <dd className={`text-sm font-bold ${monitoring.textClassName}`}>{t(monitoring.labelKey)}</dd>
                    </div>
                </dl>
            </motion.div>
        </DetailSectionStack>
    );
}
