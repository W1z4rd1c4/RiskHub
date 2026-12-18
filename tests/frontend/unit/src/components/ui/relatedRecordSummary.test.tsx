import { createRef } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { Badge } from '@/components/ui/badge';
import { RelatedRecordSummary } from '@/components/ui/related-record-summary';
import { renderInRouter, renderWithoutProviders, screen, userEvent, within } from '@test/render';

/**
 * #188 criteria 2, 6-8: one related-record summary in a compact (collection card) and an
 * expanded (primary single relationship) variant that share the identity/title, metadata,
 * status and action-slot rules. These tests observe rendered roles, names and behaviour.
 */

const metadata = [
    { id: 'process', label: 'Process', value: 'Claims handling' },
    { id: 'owner', label: 'Owner', value: 'Jana Nováková', detail: 'jana@example.test' },
];

describe('RelatedRecordSummary', () => {
    it.each(['compact', 'expanded'] as const)(
        'names the %s summary by its title, shows the identifier as its own element and lists metadata as a description list',
        (variant) => {
            renderWithoutProviders(
                <RelatedRecordSummary
                    variant={variant}
                    identifier="R-0042"
                    title="Cloud concentration"
                    kind="Risk"
                    metadata={metadata}
                    statuses={<Badge tone="success">High</Badge>}
                />,
            );

            // D1 (#185/#188): the identifier is its own element, never part of the title or name.
            const article = screen.getByRole('article', { name: 'Cloud concentration' });
            const heading = within(article).getByRole('heading', { level: 3, name: 'Cloud concentration' });
            const identifier = within(article).getByText('R-0042');
            expect(heading).not.toHaveTextContent('R-0042');
            expect(heading.contains(identifier)).toBe(false);
            expect(within(article).getByText('Risk')).toBeInTheDocument();
            expect(within(article).getByText('High')).toBeInTheDocument();
            const terms = within(article).getAllByRole('term').map((term) => term.textContent);
            expect(terms).toEqual(['Process', 'Owner']);
            const definitions = within(article).getAllByRole('definition');
            expect(definitions[0]).toHaveTextContent('Claims handling');
            expect(definitions[1]).toHaveTextContent('Jana Nováková');
            expect(within(definitions[1]).getByText('jana@example.test')).toBeVisible();
        },
    );

    it('is static without an action: no control, no hover affordance', () => {
        renderWithoutProviders(
            <>
                <RelatedRecordSummary title="Static record" />
                <RelatedRecordSummary title="Action record" action={{ onActivate: vi.fn() }} />
            </>,
        );
        expect(screen.queryByRole('link')).not.toBeInTheDocument();
        const staticCard = screen.getByRole('article', { name: 'Static record' });
        const actionCard = screen.getByRole('article', { name: 'Action record' });
        expect(within(staticCard).queryByRole('button')).not.toBeInTheDocument();
        expect(staticCard).not.toHaveAttribute('data-interactive');
        // C1-P2: only the summary with an action takes the shared hover recipe (`interactive-card`);
        // the computed hover surface is measured in tests/frontend/e2e/ui-related-records.spec.ts.
        expect(staticCard).not.toHaveClass('interactive-card');
        expect(actionCard).toHaveAttribute('data-interactive', 'true');
        expect(actionCard).toHaveClass('interactive-card');
    });

    it('forwards its ref to the article and names itself for DevTools (#188 C1-S4)', () => {
        const ref = createRef<HTMLElement>();
        renderWithoutProviders(<RelatedRecordSummary ref={ref} title="Referenced record" />);
        expect(ref.current).toBe(screen.getByRole('article', { name: 'Referenced record' }));
        expect(RelatedRecordSummary.displayName).toBe('RelatedRecordSummary');
    });

    it('makes the title the one keyboard action of a compact summary and forwards activation', async () => {
        const user = userEvent.setup({ delay: null });
        const onActivate = vi.fn();
        renderWithoutProviders(
            <RelatedRecordSummary identifier="C-7" title="Access review" action={{ onActivate }} />,
        );

        // D1: the action is named by the title and described by the identifier.
        const action = screen.getByRole('button', { name: 'Access review' });
        expect(action).toHaveAccessibleDescription('C-7');
        expect(screen.getByRole('heading', { level: 3 })).toContainElement(action);
        expect(screen.getByRole('article')).toHaveAttribute('data-interactive', 'true');
        await user.tab();
        expect(action).toHaveFocus();
        await user.keyboard('{Enter}');
        await user.keyboard(' ');
        expect(onActivate).toHaveBeenCalledTimes(2);
        expect(onActivate.mock.calls[0][0]).toHaveProperty('type', 'click');
    });

    it('renders a labelled link action in the action slot, named by the title and the visible action copy', () => {
        renderInRouter(
            <RelatedRecordSummary
                variant="expanded"
                identifier="R-0042"
                title="Cloud concentration"
                description="Concentration in one provider"
                action={{ href: '/risks/42', label: 'View the risk', labelTestId: 'risk-action' }}
            />,
        );

        const link = screen.getByRole('link', { name: /^Cloud concentration\s+View the risk$/ });
        expect(link).toHaveAccessibleDescription('R-0042');
        expect(link).toHaveAttribute('href', '/risks/42');
        const label = within(link).getByTestId('risk-action');
        expect(label).toHaveTextContent('View the risk');
        expect(label).toBeVisible();
        // The heading stays a heading; the link is not nested in it.
        expect(screen.getByRole('heading', { level: 3 })).not.toContainElement(link);
        expect(screen.getByText('Concentration in one provider')).toBeVisible();
    });

    it('states an archived record with an explicit neutral status and keeps the action enabled', async () => {
        const user = userEvent.setup({ delay: null });
        const onActivate = vi.fn();
        renderWithoutProviders(
            <RelatedRecordSummary
                title="Retired control"
                archivedLabel="Archived"
                statuses={<Badge tone="danger">Failed</Badge>}
                action={{ onActivate }}
            />,
        );

        const article = screen.getByRole('article', { name: /Retired control/ });
        expect(article).toHaveAttribute('data-archived', 'true');
        const status = within(article).getByText('Archived');
        expect(status).toHaveAttribute('data-tone', 'neutral');
        // Domain statuses keep their own meaning next to the lifecycle status.
        expect(within(article).getByText('Failed')).toHaveAttribute('data-tone', 'danger');
        const action = within(article).getByRole('button', { name: /Retired control/ });
        expect(action).toBeEnabled();
        expect(action).not.toHaveAttribute('aria-disabled');
        await user.click(action);
        expect(onActivate).toHaveBeenCalledOnce();
        // Rendered legibility (no dimmed container) is measured in the browser:
        // tests/frontend/e2e/ui-related-records.spec.ts.
    });

    it('supports a level-4 title under a level-3 group heading', () => {
        renderWithoutProviders(<RelatedRecordSummary title="Nested record" titleAs="h4" />);
        expect(screen.getByRole('heading', { level: 4, name: 'Nested record' })).toBeInTheDocument();
    });

    it('keeps the domain body inside the summary', () => {
        renderWithoutProviders(
            <RelatedRecordSummary title="With body">
                <p>Gauge body</p>
            </RelatedRecordSummary>,
        );
        expect(within(screen.getByRole('article')).getByText('Gauge body')).toBeInTheDocument();
    });
});
