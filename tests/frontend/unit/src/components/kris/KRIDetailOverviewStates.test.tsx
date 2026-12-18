import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { KRIDetailOverviewTab } from '@/components/kris/KRIDetailOverviewTab';
import i18n from '@/i18n';
import type { CollectionOutcome } from '@/pages/shared/collectionPageState';
import type { KeyRiskIndicator } from '@/types/kri';
import type { Risk } from '@/types/risk';
import { renderWithoutProviders, screen, within } from '@test/render';

/**
 * #191 (UIC-16): the linked-Risk section of the KRI overview renders each collection outcome
 * with the shared state primitives inside its own section. Loading, empty, unavailable (403 /
 * 404, conflated by the read contract) and error stay distinct, and the safe sibling sections
 * (current value, reporting, metadata) stay on screen whatever the linked Risk does.
 */

const kri = {
    id: 1,
    risk_id: 42,
    metric_name: 'Loss Ratio',
    description: 'desc',
    current_value: 15,
    lower_limit: 10,
    upper_limit: 20,
    unit: '%',
    breach_status: 'within',
    last_updated: '2026-04-19T00:00:00Z',
    created_at: '2026-04-19T00:00:00Z',
    frequency: 'monthly',
    monitoring_status: 'optimal',
} as KeyRiskIndicator;

const linkedRisk = {
    id: 42,
    name: 'Cloud concentration risk',
    description: 'Concentration in one cloud provider',
    process: 'ICT operations',
} as Risk;

function renderOverview(outcome: CollectionOutcome, risk: Risk | null = null, onRetry = vi.fn()) {
    renderWithoutProviders(
        <MemoryRouter>
            <KRIDetailOverviewTab
                kri={kri}
                linkedRisk={risk}
                linkedRiskOutcome={outcome}
                onRetryLinkedRisk={onRetry}
                dueDate={null}
                formatNumber={(value) => String(value)}
            />
        </MemoryRouter>,
    );
    return { onRetry, section: screen.getByTestId('kri-linked-risk-section') };
}

function expectSafeSiblingsVisible() {
    expect(screen.getByRole('heading', { name: 'Current Value' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Reporting' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Metadata' })).toBeVisible();
}

afterEach(async () => {
    await i18n.changeLanguage('en');
});

describe('KRI overview linked-Risk section states (#191)', () => {
    it('announces first load inside the section without replacing its siblings', () => {
        const { section } = renderOverview({ kind: 'initial-loading' });
        expect(within(section).getByRole('status')).toHaveTextContent('Loading...');
        expect(within(section).queryByRole('alert')).not.toBeInTheDocument();
        expectSafeSiblingsVisible();
    });

    it('shows a failed read as a section alert with a keyboard Retry, keeping siblings and focus', async () => {
        const user = userEvent.setup({ delay: null });
        const { onRetry, section } = renderOverview({ kind: 'fatal-error', errorKey: 'errorKeys.unexpected', isRetrying: false });
        const alert = within(section).getByRole('alert');
        expect(alert).toHaveTextContent('Failed to load data.');
        // A section failure is not framed as a second card inside the section card.
        expect(alert.closest('[data-slot="card"]')).toBe(section);
        expect(document.activeElement).toBe(document.body);
        expectSafeSiblingsVisible();

        const retry = within(alert).getByRole('button', { name: 'Retry' });
        retry.focus();
        await user.keyboard('{Enter}');
        expect(onRetry).toHaveBeenCalledTimes(1);
    });

    it('shows an unavailable linked Risk as restricted, not as a failure or as empty', () => {
        const { section } = renderOverview({ kind: 'denied' });
        expect(within(section).getByRole('heading', { name: 'Linked risk unavailable' })).toBeVisible();
        expect(section).toHaveTextContent('The linked risk cannot be shown to you.');
        expect(within(section).queryByRole('alert')).not.toBeInTheDocument();
        expect(within(section).queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
        expect(section).not.toHaveTextContent('Failed to load data.');
        expect(section).not.toHaveTextContent('No detailed risk information available');
        expectSafeSiblingsVisible();
    });

    it('shows a KRI without a linked Risk as a genuine empty state', () => {
        const { section } = renderOverview({ kind: 'empty', isRefreshing: false });
        const empty = within(section).getByRole('status');
        expect(empty).toHaveTextContent('No detailed risk information available');
        expect(empty).toHaveAttribute('data-kind', 'no-data');
        expect(within(section).queryByRole('alert')).not.toBeInTheDocument();
    });

    it('keeps the retained Risk under a stale banner after a refresh failure', () => {
        const { section } = renderOverview({ kind: 'stale-with-error', errorKey: 'errorKeys.unexpected', isRetrying: false }, linkedRisk);
        expect(within(section).getByRole('alert')).toHaveTextContent('The last successful version remains visible.');
        expect(within(section).getByRole('link', { name: /Cloud concentration risk/ })).toBeVisible();
    });

    it('localizes the restricted state for Czech', async () => {
        await i18n.changeLanguage('cs');
        const { section } = renderOverview({ kind: 'denied' });
        expect(within(section).getByRole('heading', { name: 'Navázané riziko není k dispozici' })).toBeVisible();
    });
});
