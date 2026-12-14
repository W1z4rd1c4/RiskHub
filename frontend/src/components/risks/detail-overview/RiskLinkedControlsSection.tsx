import type { LinkMutationContinuation } from '@/lib/governedMutationOutcome';
import { motion } from 'framer-motion';
import { CheckCircle2, Link as LinkIcon, Plus } from 'lucide-react';

import { ControlCreateDialog } from '@/components/ControlCreateDialog';
import { LinkManagementDialog } from '@/components/LinkManagementDialog';
import { ControlGaugeCard } from '@/components/controls/ControlGaugeCard';
import { Button } from '@/components/ui/button';
import { CardHeader, CardTitle } from '@/components/ui/card';
import { useTranslation } from '@/i18n/hooks';
import type { ControlEffectiveness, RiskControlLink } from '@/types/risk';

type DialogMode = 'both' | 'search-only' | 'links-only';

interface RiskLinkedControlsSectionProps {
    linkedControls: RiskControlLink[];
    activeControls: RiskControlLink[];
    draftControls: RiskControlLink[];
    archivedControls: RiskControlLink[];
    isLinkDialogOpen: boolean;
    setIsLinkDialogOpen: (open: boolean) => void;
    dialogMode: DialogMode;
    setDialogMode: (mode: DialogMode) => void;
    isCreateDialogOpen: boolean;
    setIsCreateDialogOpen: (open: boolean) => void;
    onLinkControl: (controlId: number, effectiveness: ControlEffectiveness, notes?: string) => Promise<LinkMutationContinuation>;
    onUnlinkControl: (controlId: number) => Promise<LinkMutationContinuation>;
    onOpenCreateControl: () => void;
    onNavigateToControl: (controlId: number) => void;
    onRefreshData: () => void;
    canCreateLinkedControl: boolean;
    canLinkControls: boolean;
    canUnlinkControls: boolean;
}

export function RiskLinkedControlsSection({
    linkedControls,
    activeControls,
    draftControls,
    archivedControls,
    isLinkDialogOpen,
    setIsLinkDialogOpen,
    dialogMode,
    setDialogMode,
    isCreateDialogOpen,
    setIsCreateDialogOpen,
    onLinkControl,
    onUnlinkControl,
    onOpenCreateControl,
    onNavigateToControl,
    onRefreshData,
    canCreateLinkedControl,
    canLinkControls,
    canUnlinkControls,
}: RiskLinkedControlsSectionProps) {
    const { t } = useTranslation(['risks', 'common']);
    const hasControls = activeControls.length > 0 || draftControls.length > 0 || archivedControls.length > 0;

    return (
        <motion.div
            initial={{ opacity: 1, x: -20 }}
            animate={{ opacity: 1, x: 0 }}
            className="glass-card"
        >
            <CardHeader
                icon={CheckCircle2}
                title={t('overview.mitigating_controls', { ns: 'risks' })}
                divider
                actions={canLinkControls ? (
                    <>
                        <Button
                            variant="outline"
                            size="compact"
                            onClick={() => {
                                setDialogMode('search-only');
                                setIsLinkDialogOpen(true);
                            }}
                        >
                            <LinkIcon aria-hidden="true" />
                            {t('overview.link_existing', { ns: 'risks' })}
                        </Button>
                        {canCreateLinkedControl && (
                            <Button
                                variant="outline"
                                size="compact"
                                onClick={onOpenCreateControl}
                                title={t('overview.create_new_control', { ns: 'risks' })}
                            >
                                <Plus aria-hidden="true" />
                                {t('common:actions.add_control')}
                            </Button>
                        )}
                    </>
                ) : undefined}
            />

            {!hasControls ? (
                <div className="py-10 text-center border-2 border-dashed border-border rounded-2xl">
                    <p className="text-xs text-muted-foreground font-medium">{t('overview.no_controls_linked', { ns: 'risks' })}</p>
                </div>
            ) : (
                <>
                    <ControlGroup links={activeControls} onNavigateToControl={onNavigateToControl} gapClassName="gap-6" />
                    {draftControls.length > 0 && (
                        <div className="mt-8">
                            <CardTitle as="h3" className="mb-4 flex items-center gap-2">
                                <span aria-hidden="true" className="w-2 h-2 rounded-full bg-warning" />
                                {t('overview.draft_controls', { ns: 'risks', count: draftControls.length })}
                            </CardTitle>
                            {/* GAP-D-14: no whole-group opacity; each card carries its own status badge. */}
                            <ControlGroup
                                links={draftControls}
                                onNavigateToControl={onNavigateToControl}
                                gapClassName="gap-4"
                                lifecycle="draft"
                            />
                            <p className="text-xs text-muted-foreground italic mt-3">{t('overview.draft_controls_help', { ns: 'risks' })}</p>
                        </div>
                    )}
                    {archivedControls.length > 0 && (
                        <div className="mt-8">
                            <CardTitle as="h3" className="mb-4 flex items-center gap-2">
                                <span aria-hidden="true" className="w-2 h-2 rounded-full bg-muted-foreground" />
                                {t('overview.archived_controls', { ns: 'risks', count: archivedControls.length })}
                            </CardTitle>
                            <ControlGroup
                                links={archivedControls}
                                onNavigateToControl={onNavigateToControl}
                                gapClassName="gap-4"
                                lifecycle="archived"
                            />
                        </div>
                    )}
                </>
            )}

            {canUnlinkControls && (
                <Button
                    variant="outline"
                    className="mt-6 w-full border-dashed"
                    onClick={() => {
                        setDialogMode('links-only');
                        setIsLinkDialogOpen(true);
                    }}
                >
                    {t('overview.manage_existing_links', { ns: 'risks' })}
                </Button>
            )}

            <LinkManagementDialog
                isOpen={isLinkDialogOpen}
                onClose={() => setIsLinkDialogOpen(false)}
                mode="risk-to-control"
                existingLinks={linkedControls}
                onLink={onLinkControl}
                onUnlink={onUnlinkControl}
                showSearch={canLinkControls && dialogMode !== 'links-only'}
                showLinks={canUnlinkControls && dialogMode !== 'search-only'}
            />

            <ControlCreateDialog
                isOpen={isCreateDialogOpen}
                onClose={() => setIsCreateDialogOpen(false)}
                onSuccess={() => {
                    // A partial outcome (control saved, risk link failed) is a
                    // warning toast raised by the control form itself (D9).
                    setIsCreateDialogOpen(false);
                    onRefreshData();
                }}
            />
        </motion.div>
    );
}

function ControlGroup({
    links,
    onNavigateToControl,
    gapClassName,
    lifecycle,
}: {
    links: RiskControlLink[];
    onNavigateToControl: (controlId: number) => void;
    gapClassName: string;
    /** Draft / archived groups sit under their own `h3`, so their card titles are `h4`. */
    lifecycle?: 'draft' | 'archived';
}) {
    if (links.length === 0) {
        return null;
    }

    return (
        <div className={`grid ${gapClassName} sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4`}>
            {links.map((link) => (
                <ControlGaugeCard
                    key={link.id}
                    control={link.control}
                    effectiveness={link.effectiveness}
                    notes={link.notes}
                    lifecycle={lifecycle}
                    titleAs={lifecycle ? 'h4' : 'h3'}
                    onClick={() => link.control && onNavigateToControl(link.control.id)}
                />
            ))}
        </div>
    );
}
