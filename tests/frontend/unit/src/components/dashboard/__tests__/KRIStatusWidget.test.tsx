import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi, beforeEach } from 'vitest';

const getOverdueMock = vi.hoisted(() => vi.fn());
const getDueSoonMock = vi.hoisted(() => vi.fn());
const dashboardScope = vi.hoisted(() => ({ departmentId: null as number | null }));

vi.mock('@/i18n/hooks', () => {
    const t = (key: string, options?: { shown?: number; total?: number }) => (
        key === 'kri.showing' && options
            ? `Showing ${options.shown} of ${options.total}`
            : key
    );
    return {
        useTranslation: () => ({
            t,
            i18n: { language: 'en' },
        }),
    };
});

vi.mock('@/contexts/DashboardFilterContext', () => ({
    useDashboardFilters: () => ({
        filters: {
            departmentId: dashboardScope.departmentId,
        },
    }),
    useDashboardFilterSelector: (selector: (state: { filters: { departmentId: number | null } }) => unknown) => selector({
        filters: {
            departmentId: dashboardScope.departmentId,
        },
    }),
}));

vi.mock('@/services/kriApi', () => ({
    kriApi: {
        getOverdue: getOverdueMock,
        getDueSoon: getDueSoonMock,
    },
}));

import { KRIStatusWidget } from '@/components/dashboard/KRIStatusWidget';

function LocationProbe() {
    const location = useLocation();
    return <div data-testid="location">{location.pathname}{location.search}</div>;
}

describe('KRIStatusWidget drilldown', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        dashboardScope.departmentId = null;
        getOverdueMock.mockResolvedValue([
            {
                kri_id: 10,
                metric_name: 'Overdue KRI',
                frequency: 'quarterly',
                period_end: '2026-03-31',
                due_date: '2026-04-05',
                days_overdue: 3,
                risk_id: 7,
            },
        ]);
        getDueSoonMock.mockResolvedValue([
            {
                kri_id: 11,
                metric_name: 'Due Soon KRI',
                frequency: 'quarterly',
                period_end: '2026-03-31',
                due_date: '2026-04-05',
                days_until_due: 2,
                risk_id: 8,
            },
        ]);
    });

    it.each(['upcoming', 'overdue'] as const)('keeps the fetched department in the %s destination (DEF-07)', async (tab) => {
        dashboardScope.departmentId = 17;
        render(<MemoryRouter><KRIStatusWidget /></MemoryRouter>);
        await screen.findByText('Due Soon KRI');
        if (tab === 'overdue') await userEvent.setup({ delay: null }).click(screen.getByRole('tab', { name: 'kri.overdue' }));
        await screen.findByText(tab === 'overdue' ? 'Overdue KRI' : 'Due Soon KRI');
        expect(getDueSoonMock).toHaveBeenCalledWith({ department_id: 17 });
        expect(getOverdueMock).toHaveBeenCalledWith({ department_id: 17 });
        const link = screen.getByRole('link', { name: tab === 'overdue' ? 'kri.view_all_overdue' : 'kri.view_upcoming' });
        const url = new URL(link.getAttribute('href')!, 'https://riskhub.test');
        expect(JSON.parse(url.searchParams.get('filters') ?? '{}')).toEqual({
            department_id: 17,
            ...(tab === 'overdue' ? { monitoring_status: 'not_submitted' } : { timeliness_status: 'due_soon' }),
        });
    });

    it('opens overdue when upcoming is empty and respects a manual tab choice within that scope', async () => {
        getDueSoonMock.mockResolvedValue([]);
        const ui = userEvent.setup({ delay: null });
        const { rerender } = render(<MemoryRouter><KRIStatusWidget /></MemoryRouter>);
        expect(await screen.findByText('Overdue KRI')).toBeInTheDocument();
        await ui.click(screen.getByRole('tab', { name: 'kri.upcoming' }));
        expect(screen.getByText('kri.no_due_next_7')).toBeInTheDocument();
        dashboardScope.departmentId = 5;
        rerender(<MemoryRouter><KRIStatusWidget /></MemoryRouter>);
        expect(await screen.findByText('Overdue KRI')).toBeInTheDocument();
    });

    it('routes the upcoming tab to the due-soon KRI list mode', async () => {
        render(
            <MemoryRouter initialEntries={['/']}>
                <Routes>
                    <Route
                        path="/"
                        element={
                            <>
                                <KRIStatusWidget />
                                <LocationProbe />
                            </>
                        }
                    />
                    <Route path="/kris" element={<LocationProbe />} />
                </Routes>
            </MemoryRouter>
        );

        await screen.findByText('Due Soon KRI');
        const ui = userEvent.setup({ delay: null });
        await ui.click(screen.getByText('kri.view_upcoming'));

        await waitFor(() => {
            expect(screen.getByTestId('location')).toHaveTextContent('/kris?filters=' + encodeURIComponent(JSON.stringify({ timeliness_status: 'due_soon' })));
        });
    });

    it('routes the overdue tab to the canonical not-submitted KRI filter', async () => {
        render(
            <MemoryRouter initialEntries={['/']}>
                <Routes>
                    <Route
                        path="/"
                        element={
                            <>
                                <KRIStatusWidget />
                                <LocationProbe />
                            </>
                        }
                    />
                    <Route path="/kris" element={<LocationProbe />} />
                </Routes>
            </MemoryRouter>
        );

        await screen.findByText('Due Soon KRI');
        const ui = userEvent.setup({ delay: null });
        await ui.click(screen.getByText('kri.overdue'));
        await screen.findByText('Overdue KRI');
        await ui.click(screen.getByText('kri.view_all_overdue'));

        await waitFor(() => {
            expect(screen.getByTestId('location')).toHaveTextContent('/kris?filters=' + encodeURIComponent(JSON.stringify({ monitoring_status: 'not_submitted' })));
        });
    });

    it('switches the upcoming and overdue panels through an accessible tablist', async () => {
        render(
            <MemoryRouter>
                <KRIStatusWidget />
            </MemoryRouter>,
        );

        await screen.findByText('Due Soon KRI');
        expect(screen.getByRole('tablist', { name: 'kri.status_views_label' })).toBeInTheDocument();
        const upcomingTab = screen.getByRole('tab', { name: 'kri.upcoming' });
        const overdueTab = screen.getByRole('tab', { name: 'kri.overdue' });
        expect(upcomingTab).toHaveAttribute('aria-selected', 'true');
        expect(overdueTab).toHaveAttribute('aria-selected', 'false');
        expect(screen.getByRole('tabpanel')).toHaveAttribute('aria-labelledby', upcomingTab.id);

        const ui = userEvent.setup({ delay: null });
        await ui.click(overdueTab);

        expect(overdueTab).toHaveAttribute('aria-selected', 'true');
        expect(upcomingTab).toHaveAttribute('aria-selected', 'false');
        expect(await screen.findByText('Overdue KRI')).toBeInTheDocument();
        expect(screen.queryByText('Due Soon KRI')).not.toBeInTheDocument();
        expect(screen.getByRole('tabpanel')).toHaveAttribute('aria-labelledby', overdueTab.id);
    });

    it('keeps the exact total while showing only the first five upcoming KRIs', async () => {
        getDueSoonMock.mockResolvedValue(
            Array.from({ length: 6 }, (_, index) => ({
                kri_id: index + 1,
                metric_name: `Due Soon ${index + 1}`,
                frequency: 'quarterly',
                period_end: '2026-03-31',
                due_date: '2026-04-05',
                days_until_due: index + 1,
                risk_id: index + 1,
            })),
        );

        render(
            <MemoryRouter>
                <KRIStatusWidget />
            </MemoryRouter>,
        );

        expect(await screen.findByText('Showing 5 of 6')).toBeInTheDocument();
        expect(screen.getByText('Due Soon 5')).toBeInTheDocument();
        expect(screen.queryByText('Due Soon 6')).not.toBeInTheDocument();
    });

    it('links each KRI row and shows its translated frequency, not the raw code', async () => {
        render(
            <MemoryRouter>
                <KRIStatusWidget />
            </MemoryRouter>,
        );

        const row = await screen.findByRole('link', { name: /Due Soon KRI/ });
        expect(row).toHaveAttribute('href', '/kris/11');
        // The mocked `t` echoes keys: the frequency goes through `kris:frequencies.*` (GAP-D-02).
        expect(row).toHaveTextContent('kris:frequencies.quarterly');
        expect(row).toHaveTextContent('kri.days_until_due');
        expect(screen.getByRole('heading', { level: 2, name: 'kri.status_title' })).toBeInTheDocument();
    });
});
