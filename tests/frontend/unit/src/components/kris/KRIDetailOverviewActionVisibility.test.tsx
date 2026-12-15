import type * as HooksModule from '@/i18n/hooks';
import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import { KRIDetailOverviewTab } from '@/components/kris/KRIDetailOverviewTab';
import type { KeyRiskIndicator } from '@/types/kri';
import type { Risk } from '@/types/risk';
import { containingText } from '@test/matchers';

vi.mock('@/i18n/hooks', async (importOriginal) => ({
    ...(await importOriginal<typeof HooksModule>()),
    useTranslation: () => ({
        t: (key: string, fallback?: string | { ns?: string }) => typeof fallback === 'string' ? fallback : key,
        i18n: { language: 'en' },
    }),
}));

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

function renderOverview() {
    return render(
        <MemoryRouter>
            <KRIDetailOverviewTab
                kri={kri}
                linkedRisk={linkedRisk}
                linkedRiskOutcome={{ kind: 'content', isRefreshing: false }}
                onRetryLinkedRisk={vi.fn()}
                dueDate={null}
                formatNumber={(value) => String(value)}
            />
        </MemoryRouter>,
    );
}

/** Utility classes that hide content until a pointer hovers or keyboard focus lands (UIC-17). */
const HOVER_ONLY_REVEAL = /(?:^|\s)(?:opacity-0|invisible|sr-only|-?translate-x-\d+|[\w/-]+:(?:opacity-100|visible|not-sr-only))(?=\s|$)/;

describe('KRI overview linked-Risk action (#191, UIC-17)', () => {
    it('names the linked-Risk link with its always-visible action copy', () => {
        renderOverview();
        const link = screen.getByRole('link', { name: /Cloud concentration risk/ });
        expect(screen.getAllByRole('link', { name: containingText('overview.view_complete_risk_analysis') })).toContain(link);
        const action = within(link).getByTestId('kri-linked-risk-action');
        expect(action).toHaveTextContent('overview.view_complete_risk_analysis');
        expect(action).toBeVisible();
        expect(action.closest('[aria-hidden="true"]')).toBeNull();
    });

    it('does not gate the action copy behind hover or focus reveal utilities', () => {
        renderOverview();
        const action = screen.getByTestId('kri-linked-risk-action');
        for (let element: HTMLElement | null = action; element && element.tagName !== 'A'; element = element.parentElement) {
            expect(element.className).not.toMatch(HOVER_ONLY_REVEAL);
        }
    });

    it('owns one section stack: summary row, linked Risk, metadata', () => {
        renderOverview();
        const stack = screen.getByTestId('kri-overview-sections');
        expect(stack.children).toHaveLength(3);
        expect(within(stack.children[1] as HTMLElement).getByRole('link', { name: /Cloud concentration risk/ })).toBeInTheDocument();
    });
});
