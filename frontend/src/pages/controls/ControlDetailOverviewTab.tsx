import type { MouseEvent } from 'react';
import { motion } from 'framer-motion';
import { BarChart3, BookOpen, Building2, Calendar, ShieldAlert, User } from 'lucide-react';

import { UserAvatar } from '@/components/access/UserAvatar';
import { LinkManagementDialog } from '@/components/LinkManagementDialog';
import { RiskQuickViewModal } from '@/components/RiskQuickViewModal';
import { Badge, SeverityBadge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { CardHeader, CardTitle } from '@/components/ui/card';
import { InlineMessage } from '@/components/ui/inline-message';
import { RelatedRecordSummary, type RelatedRecordMetadataItem } from '@/components/ui/related-record-summary';
import { AccessDeniedState, EmptyState, ErrorState, LoadingState } from '@/components/ui/state';
import { translateUiMessage } from '@/i18n/hooks';
import { getControlEffectivenessMeta } from '@/lib/monitoringStatus';
import { ordinalSeverityBand } from '@/lib/severity';
import { formatControlForm, formatControlFrequency } from '@/pages/controls/controlsPagePresentation';
import { DetailSectionStack } from '@/pages/detail/DetailSection';
import type { Control, ControlRiskLink } from '@/types/control';
import type { ControlEffectiveness, Risk } from '@/types/risk';

type TranslateFn = (key: string, options?: Record<string, unknown>) => string;

type ControlDetailOverviewTabProps = {
    control: Control;
    t: TranslateFn;
    linkedRisks: ControlRiskLink[];
    activeLinkedRisks: ControlRiskLink[];
    archivedLinkedRisks: ControlRiskLink[];
    canLinkRisk: boolean;
    canUnlinkRisk: boolean;
    linkErrorKey: string | null;
    linkedRisksErrorKey: string | null;
    linkedRisksOutcome: 'loading' | 'content' | 'empty' | 'error' | 'stale-with-error' | 'denied';
    isLinkDialogOpen: boolean;
    selectedRisk: Risk | null;
    isRiskModalOpen: boolean;
    onOpenLinkDialog: () => void;
    onCloseLinkDialog: () => void;
    onLinkRisk: (riskId: number, effectiveness: ControlEffectiveness, notes?: string) => Promise<void>;
    onUnlinkRisk: (riskId: number) => Promise<void>;
    onRiskClick: (riskId: number, event: MouseEvent) => void | Promise<void>;
    onCloseRiskModal: () => void;
    onRetryLinkedRisks: () => void;
};

/**
 * One linked risk as a compact `RelatedRecordSummary` (#188): the risk code and
 * name open the risk quick view; an archived risk states its status instead of
 * being dimmed (GAP-D-14), and the link effectiveness keeps its three status
 * tones and translated label (PG-19).
 */
function LinkedRiskCard({
    link,
    isArchived = false,
    onRiskClick,
    t,
}: {
    link: ControlRiskLink;
    isArchived?: boolean;
    onRiskClick: (riskId: number, event: MouseEvent) => void | Promise<void>;
    t: TranslateFn;
}) {
    const effectiveness = getControlEffectivenessMeta(link.effectiveness);
    const metadata: RelatedRecordMetadataItem[] = [];
    if (link.risk?.process) {
        metadata.push({ id: 'process', label: t('common:labels.process'), value: link.risk.process });
    }
    metadata.push({
        id: 'effectiveness',
        label: t('controls:form.labels.effectiveness'),
        value: <Badge tone={effectiveness.tone}>{effectiveness.labelKey ? t(effectiveness.labelKey) : link.effectiveness}</Badge>,
    });
    return (
        <RelatedRecordSummary
            kind={t('common:labels.risk')}
            identifier={link.risk?.risk_id_code}
            title={link.risk?.name || t('controls:detail.unnamed_risk')}
            titleAs={isArchived ? 'h4' : 'h3'}
            archivedLabel={isArchived ? t('risks:status.archived') : undefined}
            description={link.risk?.description}
            metadata={metadata}
            action={{ onActivate: (event) => { void onRiskClick(link.risk_id, event); } }}
        >
            {link.notes ? (
                <p className="text-xs font-medium italic text-muted-foreground [overflow-wrap:anywhere]">
                    {t('common:labels.quoted', { text: link.notes })}
                </p>
            ) : null}
        </RelatedRecordSummary>
    );
}

// #191: the summary cards enter together; no per-card stagger.
const container = {
    hidden: { opacity: 1 },
    show: { opacity: 1 },
};

const item = {
    hidden: { opacity: 1, y: 20 },
    show: { opacity: 1, y: 0 },
};

export function ControlDetailOverviewTab({
    control,
    t,
    linkedRisks,
    activeLinkedRisks,
    archivedLinkedRisks,
    canLinkRisk,
    canUnlinkRisk,
    linkErrorKey,
    linkedRisksErrorKey,
    linkedRisksOutcome,
    isLinkDialogOpen,
    selectedRisk,
    isRiskModalOpen,
    onOpenLinkDialog,
    onCloseLinkDialog,
    onLinkRisk,
    onUnlinkRisk,
    onRiskClick,
    onCloseRiskModal,
    onRetryLinkedRisks,
}: ControlDetailOverviewTabProps) {
    return (
        <DetailSectionStack testId="control-overview-sections">
            <motion.div
                variants={container}
                initial={false}
                animate="show"
                className="grid gap-6 md:grid-cols-2 lg:grid-cols-3"
            >
                <motion.div variants={item} className="glass-card flex flex-col">
                    <CardHeader icon={BarChart3} title={t('controls:detail.standard_configuration')} divider />

                    <div className="space-y-4">
                        <div className="flex justify-between items-center group">
                            <span className="text-eyebrow">{t('controls:columns.risk_level')}</span>
                            <SeverityBadge
                                band={ordinalSeverityBand(control.risk_level)}
                                label={t('controls:columns.risk_level_value', { level: control.risk_level })}
                                className="tabular-nums"
                            />
                        </div>
                        <div className="flex justify-between items-center">
                            <span className="text-eyebrow">{t('common:labels.frequency')}</span>
                            <div className="flex items-center gap-2 text-foreground font-bold text-sm bg-tint/5 px-3 py-1 rounded-lg border border-border">
                                <Calendar className="h-3.5 w-3.5 text-accent-text" aria-hidden="true" />
                                <span>{formatControlFrequency(control.frequency, (key, fallback) => t(key, { defaultValue: fallback }))}</span>
                            </div>
                        </div>
                        <div className="flex justify-between items-center">
                            <span className="text-eyebrow">{t('controls:detail.control_form')}</span>
                            <span className="text-foreground font-bold text-sm">{formatControlForm(control.control_form, (key, fallback) => t(key, { defaultValue: fallback }))}</span>
                        </div>
                    </div>
                </motion.div>

                <motion.div variants={item} className="glass-card flex flex-col">
                    <CardHeader icon={User} title={t('controls:detail.ownership_responsibility')} divider />

                    <div className="space-y-5">
                        <div className="flex gap-3 items-start">
                            {/* GAP-D-27: the one avatar recipe (no hard-coded 'U' fallback). */}
                            <UserAvatar name={control.control_owner?.name} className="h-8 w-8 text-xs" />
                            <div>
                                <p className="text-eyebrow">{t('controls:fields.owner')}</p>
                                <p className="text-sm font-bold text-foreground leading-snug">{control.control_owner?.name || t('common:fallbacks.unassigned')}</p>
                                <p className="text-xs text-muted-foreground">{control.control_owner?.email || ''}</p>
                            </div>
                        </div>
                        <div className="flex gap-3 items-start">
                            <div className="w-8 h-8 rounded-full bg-tint/5 border border-border flex items-center justify-center text-muted-foreground">
                                <Building2 className="h-4 w-4" />
                            </div>
                            <div>
                                <p className="text-eyebrow">{t('controls:detail.department_position')}</p>
                                <p className="text-sm font-bold text-foreground leading-snug">{control.department?.name || t('controls:detail.no_department')}</p>
                                <p className="text-xs text-muted-foreground mt-0.5">
                                    {control.process_owner_position || t('common:fallbacks.not_available')}
                                </p>
                            </div>
                        </div>
                    </div>
                </motion.div>

                <motion.div variants={item} className="glass-card flex flex-col">
                    <CardHeader icon={BookOpen} title={t('controls:detail.methodology_source')} divider />

                    <div className="space-y-4">
                        <div>
                            <p className="text-eyebrow mb-1">{t('controls:detail.methodology_ref')}</p>
                            <p className="text-sm font-medium text-foreground bg-tint/5 p-2 rounded-lg border border-border font-mono truncate">
                                {control.methodology_reference || t('common:fallbacks.not_available')}
                            </p>
                        </div>
                        <div>
                            <p className="text-eyebrow mb-1">{t('controls:detail.data_source')}</p>
                            <p className="text-xs text-muted-foreground leading-relaxed italic border-l-2 border-accent/30 pl-3">
                                {control.data_source || t('controls:detail.not_specified')}
                            </p>
                        </div>
                    </div>
                </motion.div>
            </motion.div>

            <motion.div
                initial={{ opacity: 1, x: -20 }}
                animate={{ opacity: 1, x: 0 }}
                className="glass-card"
            >
                <CardHeader
                    icon={ShieldAlert}
                    title={t('controls:detail.mitigated_risks')}
                    divider
                    actions={(
                        <Badge data-testid="control-linked-risk-count" tone="success">
                            {linkedRisksOutcome === 'content'
                            || linkedRisksOutcome === 'empty'
                            || linkedRisksOutcome === 'stale-with-error'
                                ? linkedRisks.length
                                : '—'}
                        </Badge>
                    )}
                />

                {linkErrorKey && (
                    <InlineMessage tone="danger" className="mb-3">
                        {translateUiMessage(t, linkErrorKey)}
                    </InlineMessage>
                )}

                {linkedRisksOutcome === 'stale-with-error' && linkedRisksErrorKey ? (
                    <ErrorState
                        variant="banner"
                        message={t(linkedRisksErrorKey)}
                        onRetry={onRetryLinkedRisks}
                        className="mb-3"
                    />
                ) : null}

                {linkedRisksOutcome === 'loading' ? (
                    <LoadingState layout="section" label={t('common:loading.generic')} className="py-6" />
                ) : linkedRisksOutcome === 'denied' ? (
                    <AccessDeniedState
                        layout="section"
                        descriptionKey="detail.linked_risks_denied"
                        ns="controls"
                        className="py-6"
                        live
                    />
                ) : linkedRisksOutcome === 'error' && linkedRisksErrorKey ? (
                    <ErrorState
                        layout="section"
                        message={t(linkedRisksErrorKey)}
                        onRetry={onRetryLinkedRisks}
                        className="py-6"
                    />
                ) : (
                    <div className="space-y-6">
                        {activeLinkedRisks.length === 0 && archivedLinkedRisks.length === 0 ? (
                            <EmptyState layout="section" title={t('controls:empty_state.no_linked_risks')} className="py-6" />
                        ) : (
                            <>
                                {activeLinkedRisks.length > 0 && (
                                    <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
                                        {activeLinkedRisks.map((link) => (
                                            <LinkedRiskCard key={link.id} link={link} onRiskClick={onRiskClick} t={t} />
                                        ))}
                                    </div>
                                )}
                                {archivedLinkedRisks.length > 0 && (
                                    <div>
                                        <CardTitle as="h3" className="mb-3">
                                            {t('controls:detail.archived_risks', { count: archivedLinkedRisks.length })}
                                        </CardTitle>
                                        <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
                                            {archivedLinkedRisks.map((link) => (
                                                <LinkedRiskCard key={link.id} link={link} isArchived onRiskClick={onRiskClick} t={t} />
                                            ))}
                                        </div>
                                    </div>
                                )}
                            </>
                        )}
                    </div>
                )}

                {linkedRisksOutcome !== 'denied' && (canLinkRisk || canUnlinkRisk) && (
                    <Button variant="outline" className="mt-4 w-full border-dashed" onClick={onOpenLinkDialog}>
                        {t('controls:detail.manage_risk_linkage')}
                    </Button>
                )}

                <LinkManagementDialog
                    isOpen={isLinkDialogOpen && linkedRisksOutcome !== 'denied'}
                    onClose={onCloseLinkDialog}
                    mode="control-to-risk"
                    existingLinks={linkedRisks}
                    onLink={onLinkRisk}
                    onUnlink={onUnlinkRisk}
                />

                <RiskQuickViewModal
                    risk={linkedRisksOutcome === 'denied' ? null : selectedRisk}
                    isOpen={isRiskModalOpen && linkedRisksOutcome !== 'denied'}
                    onClose={onCloseRiskModal}
                />
            </motion.div>
        </DetailSectionStack>
    );
}
