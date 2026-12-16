import type { ReactNode } from 'react';

import { Card, CardHeader, type CardHeaderProps } from '@/components/ui/card';
import { cn } from '@/lib/utils';

interface DetailSectionProps {
    /** Section title, rendered as the card's `h2`. */
    title: ReactNode;
    /** Optional icon / description / actions of the card header. */
    icon?: CardHeaderProps['icon'];
    description?: CardHeaderProps['description'];
    actions?: CardHeaderProps['actions'];
    children: ReactNode;
    id?: string;
    testId?: string;
    className?: string;
}

/**
 * A titled section card on an entity detail page (audit 2026-09-30 §4.10,
 * §4.14): a `Card` (D5) with a `CardHeader` whose title is the section `h2`.
 * Put `DetailFieldList` / `DetailField` rows or a link list inside.
 */
export function DetailSection({ title, icon, description, actions, children, id, testId, className }: DetailSectionProps) {
    return (
        <Card as="section" id={id} data-testid={testId} className={cn('min-w-0', id && 'scroll-mt-5', className)}>
            <CardHeader title={title} icon={icon} description={description} actions={actions} />
            {children}
        </Card>
    );
}

/** The one named default gap between the sections of a detail overview (PageContainer rhythm). */
const DETAIL_SECTION_GAP_CLASS = 'space-y-8';

interface DetailSectionStackProps {
    children: ReactNode;
    /** Names the stack for tests, e.g. `risk-overview-sections`. */
    testId?: string;
}

/**
 * The vertical section stack of a detail overview (#183, UIC-01). A tab panel or fragment
 * has no spacing of its own, so every overview root owns its inter-section gap here; a
 * section that renders nothing leaves no orphan margin. Side-by-side summary cards stay in
 * their own grid as one section of the stack.
 */
export function DetailSectionStack({ children, testId }: DetailSectionStackProps) {
    return (
        <div data-testid={testId} className={DETAIL_SECTION_GAP_CLASS}>
            {children}
        </div>
    );
}
