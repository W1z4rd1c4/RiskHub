import { useState } from 'react';
import { motion } from 'framer-motion';
import { Link } from 'react-router-dom';

import { Button } from '@/components/ui/button';
import { Card, CardTitle } from '@/components/ui/card';
import { INSTANT_TRANSITION } from '@/lib/motion';
import type { IctCommitteePresentation } from '@/pages/ictRegisterCommittee/buildIctCommitteePresentation';

type RoiPresentation = IctCommitteePresentation['roiReadiness'];
type RoiTemplatePresentation = RoiPresentation['templates'][number];

function RoiTemplateReadiness({
    expanded,
    onToggle,
    template,
}: {
    expanded: boolean;
    onToggle: () => void;
    template: RoiTemplatePresentation;
}) {
    if (template.documentary) {
        return <p className="text-muted-foreground text-sm italic">{template.note}</p>;
    }

    if (template.rowCount === 0) {
        return <p className="text-muted-foreground text-sm">{template.noRowsLabel}</p>;
    }

    return (
        <>
            <div className="flex items-center gap-3">
                <div className="flex-1 h-2 rounded-full bg-tint/5 overflow-hidden">
                    <motion.div
                        data-testid={`committee-roi-bar-${template.code}`}
                        aria-hidden="true"
                        className={`h-full rounded-full ${template.readinessBarClass}`}
                        initial={false}
                        animate={{ width: `${template.readinessPct ?? 0}%` }}
                        transition={INSTANT_TRANSITION}
                    />
                </div>
                <span className="text-foreground font-bold tabular-nums text-sm w-16 text-right">
                    {template.readinessLabel}
                </span>
            </div>
            <div className="flex items-center gap-3 text-xs text-muted-foreground mt-1.5 font-medium">
                <span>{template.rowCountLabel}</span>
                {template.gapRowCount > 0 ? (
                    <Button
                        variant="link"
                        data-testid={`committee-roi-toggle-${template.code}`}
                        aria-expanded={expanded}
                        aria-controls={`committee-roi-gaps-${template.code}`}
                        onClick={onToggle}
                        className="h-auto p-0 text-xs font-bold text-muted-foreground underline decoration-tint/20 hover:text-accent-text hover:decoration-accent"
                    >
                        {expanded ? template.hideGapsLabel : template.showGapsLabel} ({template.gapCountLabel})
                    </Button>
                ) : (
                    <span>{template.noGapsLabel}</span>
                )}
            </div>
        </>
    );
}

function RoiTemplateRow({ template }: { template: RoiTemplatePresentation }) {
    const [expanded, setExpanded] = useState(false);

    return (
        <div className="py-3 first:pt-0 last:pb-0" data-testid={`committee-roi-template-${template.code}`}>
            <div className="flex flex-col lg:flex-row lg:items-center gap-3">
                <div className="lg:w-2/5">
                    <div className="flex items-center gap-2">
                        <span className="font-mono text-xs font-bold text-muted-foreground">{template.code}</span>
                        <span
                            className={`inline-flex h-5 items-center rounded-full px-2 text-2xs font-bold uppercase tracking-wide whitespace-nowrap ${template.coverageClass}`}
                        >
                            {template.coverageLabel}
                        </span>
                    </div>
                    <p className={`font-semibold mt-0.5 ${template.documentary ? 'text-muted-foreground' : 'text-foreground'}`}>
                        {template.name}
                    </p>
                    <p className="text-muted-foreground text-xs mt-0.5">{template.feedAndGate}</p>
                    {/* GAP-B-19: the coverage explanation is visible help text, not a `title` tooltip. */}
                    <p className="text-muted-foreground text-xs mt-0.5" data-testid={`committee-roi-coverage-hint-${template.code}`}>
                        {template.coverageHint}
                    </p>
                </div>
                <div className="flex-1">
                    <RoiTemplateReadiness
                        expanded={expanded}
                        onToggle={() => setExpanded((value) => !value)}
                        template={template}
                    />
                </div>
            </div>
            {expanded && template.gapRows.length > 0 && (
                <div
                    id={`committee-roi-gaps-${template.code}`}
                    data-testid={`committee-roi-gaps-${template.code}`}
                    className="mt-3 space-y-2 border-t border-border pt-3"
                >
                    {template.truncatedLabel && (
                        <p className="text-muted-foreground text-xs italic">{template.truncatedLabel}</p>
                    )}
                    {template.gapRows.map((row) => (
                        <div key={row.key} className="flex flex-col md:flex-row md:items-baseline gap-1.5 md:gap-3">
                            <div className="md:w-2/5 text-sm">
                                {row.href ? (
                                    <Link
                                        to={row.href}
                                        className="text-foreground font-semibold hover:text-accent-text underline decoration-tint/20 hover:decoration-accent"
                                    >
                                        {row.label}
                                    </Link>
                                ) : (
                                    <span className="text-foreground font-semibold">{row.label}</span>
                                )}
                            </div>
                            <div className="flex-1 flex flex-wrap items-center gap-1.5">
                                <span className="text-muted-foreground text-xs">{row.missingLabel}</span>
                                {row.missing.map((missing) => (
                                    <span
                                        key={missing.key}
                                        title={missing.title}
                                        className="inline-flex h-6 items-center rounded-lg bg-tint/5 px-2 text-xs font-semibold font-mono whitespace-nowrap text-foreground"
                                    >
                                        {missing.label}
                                        {missing.title !== missing.label ? <span className="sr-only"> ({missing.title})</span> : null}
                                    </span>
                                ))}
                            </div>
                        </div>
                    ))}
                </div>
            )}
        </div>
    );
}

export function IctCommitteeRoiReadinessSection({ presentation }: { presentation: RoiPresentation }) {
    return (
        <section className="space-y-4" data-testid="committee-roi">
            <div>
                <CardTitle as="h2">{presentation.title}</CardTitle>
                <p className="text-muted-foreground text-sm font-medium mt-1">{presentation.subtitle}</p>
            </div>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                <Card data-testid="committee-roi-overall">
                    <p className="text-muted-foreground text-xs font-bold min-h-8">{presentation.overallLabel}</p>
                    <p className="text-3xl font-bold text-foreground mt-1 tabular-nums">{presentation.overallValue}</p>
                </Card>
                <Card data-testid="committee-roi-total-gaps">
                    <p className="text-muted-foreground text-xs font-bold min-h-8">{presentation.totalGapsLabel}</p>
                    <p className="text-3xl font-bold text-foreground mt-1 tabular-nums">{presentation.totalGapsValue}</p>
                </Card>
            </div>
            <Card className="divide-y divide-border">
                {presentation.templates.map((template) => (
                    <RoiTemplateRow key={template.code} template={template} />
                ))}
            </Card>
        </section>
    );
}
