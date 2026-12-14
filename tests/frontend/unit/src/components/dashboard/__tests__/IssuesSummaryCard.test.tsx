import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { buildDashboardDrillthrough } from '@/pages/dashboard/dashboardStats';
import { IssuesSummaryCard } from '@/components/dashboard/IssuesSummaryCard';
import { expectLabelInName } from '@test/labelInName';

const translations: Record<string, string> = {
    'issues.summary.title': 'Issues Summary',
    'issues.summary.open': 'Open',
    'issues.summary.overdue': 'Overdue',
    'issues.summary.high_critical_open': 'High/Critical Open',
    'issues.summary.median_age_days': 'Median Age (days)',
    'issues.summary.aggregate_metric_hint': 'Aggregate metric (no direct filter)',
};

vi.mock('@/i18n/hooks', () => ({
    useTranslation: () => ({
        t: (key: string) => translations[key] ?? key,
        i18n: { language: 'en' },
    }),
    useFormat: () => ({ number: (value: number) => String(value) }),
}));

function LocationProbe() {
    const location = useLocation();
    return <output data-testid="location">{location.pathname}{location.search}</output>;
}

function renderCard(departmentId: number | null = null) {
    return render(
        <MemoryRouter>
            <IssuesSummaryCard
                links={buildDashboardDrillthrough({ departmentId }).issues}
                issueSummary={{
                    open_issues: 20,
                    overdue_issues: 8,
                    high_severity_open: 4,
                    median_days_open: 11,
                }}
            />
            <LocationProbe />
        </MemoryRouter>,
    );
}

describe('IssuesSummaryCard', () => {
    it('renders the same department and exception criteria for every count row', () => {
        renderCard(17);
        for (const [name, extra] of [
            ['Open: 20', {}], ['Overdue: 8', { overdue: true }],
            ['High/Critical Open: 4', { severity_group: 'high_critical' }],
        ] as const) {
            const url = new URL(screen.getByRole('link', { name }).getAttribute('href')!, 'https://riskhub.test');
            expect(JSON.parse(url.searchParams.get('filters')!)).toEqual({
                include_closed: false, exclude_active_exceptions: true, department_id: 17, ...extra,
            });
        }
        expect(screen.queryByRole('link', { name: /Median Age/ })).not.toBeInTheDocument();
    });

    it('renders the drill-down rows as named links, while median age remains informational', () => {
        renderCard();

        expect(screen.getByRole('heading', { level: 2, name: 'Issues Summary' })).toBeInTheDocument();
        expect(screen.getByRole('link', { name: 'Open: 20' })).toHaveAttribute(
            'href',
            '/issues?filters=' + encodeURIComponent(JSON.stringify({ include_closed: false, exclude_active_exceptions: true })),
        );
        expect(screen.getByRole('link', { name: 'Overdue: 8' })).toHaveAttribute(
            'href',
            '/issues?filters=' + encodeURIComponent(JSON.stringify({ include_closed: false, exclude_active_exceptions: true, overdue: true })),
        );
        expect(screen.getByRole('link', { name: 'High/Critical Open: 4' })).toHaveAttribute(
            'href',
            '/issues?filters=' + encodeURIComponent(JSON.stringify({ include_closed: false, exclude_active_exceptions: true, severity_group: 'high_critical' })),
        );
        expect(screen.queryByRole('link', { name: /Median Age/ })).not.toBeInTheDocument();
        expect(screen.queryByRole('button')).not.toBeInTheDocument();
        expect(screen.getByTestId('issues-summary-median_age_days')).toHaveTextContent('Median Age (days)');
        expect(screen.getAllByText('Aggregate metric (no direct filter)')).toHaveLength(1);
    });

    it('keeps each drill-down link\'s visible label and count inside its accessible name (WCAG 2.5.3)', () => {
        renderCard();

        for (const link of screen.getAllByRole('link')) expectLabelInName(link);
    });

    it('navigates to the filtered issue register on activation', () => {
        renderCard();

        fireEvent.click(screen.getByRole('link', { name: 'Overdue: 8' }));

        expect(screen.getByTestId('location')).toHaveTextContent(
            '/issues?filters=' + encodeURIComponent(JSON.stringify({ include_closed: false, exclude_active_exceptions: true, overdue: true })),
        );
    });
});
