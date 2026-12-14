import { forwardRef } from 'react';
import type { SVGProps } from 'react';
import { describe, expect, it, vi } from 'vitest';

import {
    CARD_TITLE_ROLE_CLASS,
    Card,
    CardBody,
    CardFooter,
    CardHeader,
    CardTitle,
    MotionCard,
    SECTION_TITLE_CLASS,
    cardClassName,
} from '@/components/ui/card';
import { renderWithoutProviders, screen } from '@test/render';

// lucide-react is not resolvable from the external test root; stub icons with
// the same props contract are enough for these assertions.
const FileText = forwardRef<SVGSVGElement, SVGProps<SVGSVGElement>>((props, ref) => <svg {...props} ref={ref} />);

/**
 * Audit 2026-09-30 §4.10 / roadmap 1.6 (D5, D7, DS-08): `glass` is the canonical
 * card surface, nested panels use `tone="nested"`, padding is one step on the
 * card, and section titles are headings with the §4.5 role recipes.
 */

describe('Card', () => {
    it('renders the canonical glass surface with the default p-6 padding', () => {
        renderWithoutProviders(<Card data-testid="card">Body</Card>);
        const card = screen.getByTestId('card');
        expect(card.tagName).toBe('DIV');
        expect(card).toHaveClass('glass', 'rounded-2xl', 'p-6');
        expect(card).not.toHaveClass('bg-card');
    });

    it('supports the padding steps, element and interactive hover', () => {
        renderWithoutProviders(
            <>
                <Card data-testid="none" padding="none" as="section" />
                <Card data-testid="compact" padding="compact" as="article" interactive />
            </>,
        );
        const none = screen.getByTestId('none');
        expect(none.tagName).toBe('SECTION');
        expect(none).toHaveClass('p-0');
        expect(none).not.toHaveClass('p-6');
        const compact = screen.getByTestId('compact');
        expect(compact.tagName).toBe('ARTICLE');
        expect(compact).toHaveClass('p-4', 'interactive-card');
    });

    it('renders a whole-card native action with as="button" (keeps the card padding and radius)', () => {
        const onClick = vi.fn();
        renderWithoutProviders(
            <Card as="button" interactive onClick={onClick} data-testid="group-card">
                <span>Owner</span>
                <FileText data-testid="icon" className="size-3" />
            </Card>,
        );
        const card = screen.getByRole('button', { name: 'Owner' });
        expect(card).toBe(screen.getByTestId('group-card'));
        expect(card).toHaveAttribute('type', 'button');
        expect(card).toHaveClass('glass', 'rounded-2xl', 'p-6', 'interactive-card', 'w-full', 'text-left', 'focus-ring');
        // Unlike a restyled Button, no `[&_svg]:size-4` override and no 40px control height.
        expect(card.className).not.toMatch(/\[&_svg\]|\bh-10\b|\bpx-4\b/);
        card.click();
        expect(onClick).toHaveBeenCalledTimes(1);
    });

    it('uses a solid nested surface instead of glass-in-glass', () => {
        renderWithoutProviders(
            <Card data-testid="outer">
                <Card data-testid="inner" tone="nested" padding="compact" />
            </Card>,
        );
        const inner = screen.getByTestId('inner');
        expect(inner).toHaveClass('bg-nested', 'border-border', 'rounded-xl', 'text-nested-foreground');
        expect(inner).not.toHaveClass('glass');
    });

    it('gives hosts that cannot be a Card the exact surface Card renders (#188, one source)', () => {
        renderWithoutProviders(
            <>
                <Card data-testid="default" />
                <Card data-testid="compact-interactive" padding="compact" interactive />
                <Card data-testid="nested-none" tone="nested" padding="none" />
            </>,
        );
        expect(screen.getByTestId('default').className).toBe(cardClassName());
        expect(screen.getByTestId('compact-interactive').className).toBe(cardClassName({ padding: 'compact', interactive: true }));
        expect(screen.getByTestId('nested-none').className).toBe(cardClassName({ tone: 'nested', padding: 'none' }));
        expect(cardClassName().split(/\s+/)).not.toContain('glass-card');
    });

    it('renders MotionCard as the Card element itself, consuming the motion props', () => {
        renderWithoutProviders(
            <MotionCard as="section" aria-label="Animated section" padding="compact" initial={{ opacity: 1, y: 20 }} animate={{ opacity: 1, y: 0 }}>
                Body
            </MotionCard>,
        );
        const section = screen.getByRole('region', { name: 'Animated section' });
        expect(section).toHaveTextContent('Body');
        expect(section).toHaveClass('glass', 'p-4');
        expect(section).not.toHaveAttribute('initial');
        expect(section).not.toHaveAttribute('animate');
        expect(section.parentElement?.tagName).not.toBe('SECTION');
    });

    it('marks every card surface with data-slot="card" and names MotionCard for DevTools (#188 C1-g1, C1-S4)', () => {
        renderWithoutProviders(
            <>
                <Card data-testid="plain">Plain</Card>
                <Card as="button" data-testid="action">Action</Card>
                <MotionCard data-testid="motion" initial={false}>Motion</MotionCard>
            </>,
        );
        for (const testId of ['plain', 'action', 'motion']) {
            expect(screen.getByTestId(testId)).toHaveAttribute('data-slot', 'card');
        }
        expect(MotionCard.displayName).toBe('MotionCard');
    });
});

describe('CardHeader / CardTitle', () => {
    it('renders an h2 section title by default with eyebrow, description and actions', () => {
        renderWithoutProviders(
            <Card>
                <CardHeader
                    title="Recent activity"
                    eyebrow="Overview"
                    description="Latest control executions"
                    actions={<button type="button">Refresh</button>}
                    icon={FileText}
                    titleId="recent-title"
                />
                <CardBody>Rows</CardBody>
                <CardFooter>
                    <button type="button">Save</button>
                </CardFooter>
            </Card>,
        );
        const heading = screen.getByRole('heading', { level: 2, name: 'Recent activity' });
        expect(heading).toHaveAttribute('id', 'recent-title');
        expect(heading).toHaveClass('font-heading', 'text-xl', 'font-semibold', 'text-foreground');
        expect(heading.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
        expect(screen.getByText('Overview')).toHaveClass('text-eyebrow');
        expect(screen.getByText('Latest control executions')).toHaveClass('text-muted-foreground');
        expect(screen.getByRole('button', { name: 'Refresh' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Save' }).parentElement).toHaveClass('border-t', 'border-border', 'justify-end');
    });

    it('renders an h3 subsection title when asked', () => {
        renderWithoutProviders(
            <>
                <CardHeader title="Details" titleAs="h3" />
                <CardTitle as="h3">Standalone</CardTitle>
            </>,
        );
        expect(screen.getByRole('heading', { level: 3, name: 'Details' })).toHaveClass('text-base', 'font-semibold');
        expect(screen.getByRole('heading', { level: 3, name: 'Standalone' })).toHaveClass('font-heading');
    });

    it('exposes the title role recipes for non-heading titles (#185)', () => {
        renderWithoutProviders(
            <>
                <CardTitle as="h2">Section</CardTitle>
                <CardTitle as="h3">Card</CardTitle>
            </>,
        );
        expect(screen.getByRole('heading', { level: 2, name: 'Section' })).toHaveClass(...SECTION_TITLE_CLASS.split(' '));
        expect(screen.getByRole('heading', { level: 3, name: 'Card' })).toHaveClass(...CARD_TITLE_ROLE_CLASS.split(' '));
    });

    it('owns the header-to-body spacing: one gap by default, a rule and a wider gap with divider (#185)', () => {
        renderWithoutProviders(
            <>
                <CardHeader title="Plain" />
                <CardHeader title="Summary" divider />
            </>,
        );
        const plain = screen.getByRole('heading', { name: 'Plain' }).closest('[data-slot="card-header"]');
        const divided = screen.getByRole('heading', { name: 'Summary' }).closest('[data-slot="card-header"]');
        expect(plain).toHaveClass('mb-4');
        expect(plain).not.toHaveClass('border-b');
        expect(divided).toHaveClass('mb-6', 'border-b', 'border-border', 'pb-4');
        expect(divided).not.toHaveClass('mb-4');
    });

    it('carries the card padding and rule itself when inset over an edge-to-edge body (#185)', () => {
        renderWithoutProviders(
            <Card padding="none">
                <CardHeader title="Departments" inset />
                <table><tbody><tr><td>Row</td></tr></tbody></table>
            </Card>,
        );
        const inset = screen.getByRole('heading', { name: 'Departments' }).closest('[data-slot="card-header"]');
        expect(inset).toHaveClass('p-6', 'border-b', 'border-border');
        expect(inset).not.toHaveClass('mb-4');
    });
});
