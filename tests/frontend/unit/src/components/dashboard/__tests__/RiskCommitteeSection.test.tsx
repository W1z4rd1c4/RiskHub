import type * as FormattersModule from '@/i18n/formatters';
import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { RiskCommitteeSection } from '@/components/dashboard/RiskCommitteeSection';
import { dashboardKeys } from '@/lib/queryKeys/dashboard';
import { ApiClientError } from '@/services/apiClient';
import { dashboardApi, type DashboardCommitteeSummary } from '@/services/dashboardApi';
import { createTestQueryClient } from '@test/queryClient';

vi.mock('@/i18n/hooks', async () => {
    const { formatRelativeDateValue } = await vi.importActual<typeof FormattersModule>('@/i18n/formatters');
    return {
        useFormat: () => ({ relative: (value: string) => formatRelativeDateValue(value, 'en') }),
        useTranslation: () => ({
            t: (key: string, options?: { count?: number; shown?: number; total?: number } | string) => {
                if (key === 'risk_committee.top_of_total' && typeof options === 'object') {
                    return `Top ${options.shown} of ${options.total}`;
                }
                if (key === 'sections.risk_exposure_by_dept') return 'Sum of net Risk scores';
                if (key === 'risk_committee.risk_count' && typeof options === 'object') {
                    return `${options.count} Risks`;
                }
                return key;
            },
        }),
    };
});

const quarterlyMountCount = vi.hoisted(() => ({ current: 0 }));

vi.mock('@/components/dashboard/QuarterlyComparisonWidget', async () => {
    const { useEffect } = await import('react');
    return {
        QuarterlyComparisonWidget: () => {
            useEffect(() => {
                quarterlyMountCount.current += 1;
            }, []);
            return <div>quarterly comparison</div>;
        },
    };
});

vi.mock('@/hooks/useRiskHubConfig', () => ({
    useRiskThresholds: () => ({
        thresholds: { critical: 20, high: 12, medium: 6 },
    }),
}));

vi.mock('@/services/logger', () => ({
    logError: vi.fn(),
}));

vi.mock('@/services/dashboardApi', () => ({
    dashboardApi: {
        fetchCommitteeSummary: vi.fn(),
    },
}));

function LocationProbe() {
    const location = useLocation();
    return <output data-testid="location">{location.pathname}{location.search}</output>;
}

function renderSection(queryClient = createTestQueryClient()) {
    return {
        queryClient,
        ...render(
            <QueryClientProvider client={queryClient}>
                <MemoryRouter>
                    <RiskCommitteeSection />
                    <LocationProbe />
                </MemoryRouter>
            </QueryClientProvider>,
        ),
    };
}

const emptySummary: DashboardCommitteeSummary = {
    critical_risks: [],
    critical_risks_total: 0,
    recent_activity: [],
    department_exposure: [],
    critical_vendors: [],
    critical_vendors_total: 0,
    can_view_vendors: true,
};

function populatedSummary(): DashboardCommitteeSummary {
    return {
        critical_risks: [{
            id: 1,
            risk_id_code: 'RISK-001',
            name: 'Solvency Stress',
            process: 'Capital Planning',
            description: 'Capital buffer can fall below appetite.',
            net_score: 16,
            is_priority: true,
            owner_name: 'Ava Owner',
            department_name: 'Risk',
        }],
        critical_risks_total: 6,
        critical_vendors: [{
            id: 42,
            name: 'Claims Cloud',
            process: 'Claims',
            subprocess: 'FNOL',
            risk_score_1_5: 4,
            supports_important_core_insurance_function: true,
            dora_relevant: true,
            is_significant_vendor: true,
            outsourcing_owner_name: 'Vera Vendor',
            department_name: 'Operations',
        }],
        critical_vendors_total: 7,
        can_view_vendors: true,
        department_exposure: [{
            id: 7,
            name: 'Operations',
            total_exposure: 18,
            risk_count: 3,
        }],
        recent_activity: [{
            id: 9,
            action: 'approve',
            entity_type: 'risk',
            entity_name: 'Risk approval',
            description: 'Approved a change',
            created_at: '2026-04-23T12:00:00Z',
        }],
    };
}

const fetchCommitteeSummaryMock = vi.spyOn(dashboardApi, 'fetchCommitteeSummary');

describe('RiskCommitteeSection', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.useRealTimers();
        quarterlyMountCount.current = 0;
    });

    it('shows the quarterly widget while committee summary is loading', () => {
        fetchCommitteeSummaryMock.mockReturnValue(new Promise(() => undefined));

        renderSection();

        expect(screen.getByText('quarterly comparison')).toBeInTheDocument();
        expect(fetchCommitteeSummaryMock).toHaveBeenCalledTimes(1);
    });

    it('keeps QuarterlyComparisonWidget mounted once across loading to summary transitions', async () => {
        let resolveSummary!: (value: DashboardCommitteeSummary) => void;
        fetchCommitteeSummaryMock.mockReturnValueOnce(new Promise((resolve) => {
            resolveSummary = resolve;
        }));

        renderSection();
        expect(screen.getByText('quarterly comparison')).toBeInTheDocument();
        expect(quarterlyMountCount.current).toBe(1);

        await act(async () => {
            resolveSummary(populatedSummary());
            await Promise.resolve();
        });

        expect(await screen.findByText('Solvency Stress')).toBeInTheDocument();
        expect(screen.getByText('quarterly comparison')).toBeInTheDocument();
        expect(quarterlyMountCount.current).toBe(1);
    });

    it('uses configured critical and Vendor score criteria rather than workbook or ignored legacy parameters', async () => {
        fetchCommitteeSummaryMock.mockResolvedValue(populatedSummary());
        renderSection();
        await screen.findByText('Solvency Stress');
        const risk = new URL(screen.getByRole('link', { name: 'risk_committee.view_all_critical_risks' }).getAttribute('href')!, 'https://riskhub.test');
        expect(JSON.parse(risk.searchParams.get('filters') ?? '{}')).toEqual({ critical: true });
        expect(risk.searchParams.has('net_band')).toBe(false);
        const vendor = new URL(screen.getByRole('link', { name: 'risk_committee.view_all_high_risk_vendors' }).getAttribute('href')!, risk);
        expect(JSON.parse(vendor.searchParams.get('filters') ?? '{}')).toEqual({ risk_scores: [4, 5] });
    });

    it('emits Vendor score filters consumed by the register rather than repeated legacy parameters', async () => {
        fetchCommitteeSummaryMock.mockResolvedValue(populatedSummary());
        renderSection();
        await screen.findByText('Solvency Stress');
        const vendor = new URL(screen.getByRole('link', { name: 'risk_committee.view_all_high_risk_vendors' }).getAttribute('href')!, 'https://riskhub.test');
        expect(JSON.parse(vendor.searchParams.get('filters') ?? '{}')).toEqual({ risk_scores: [4, 5] });
    });

    it('renders a committee summary load error without hiding quarterly comparison', async () => {
        fetchCommitteeSummaryMock.mockRejectedValue(new Error('boom'));

        renderSection();

        expect(await screen.findByText('errors.load_failed')).toBeInTheDocument();
        expect(screen.getByText('quarterly comparison')).toBeInTheDocument();
    });

    it('renders empty-state messages for each committee section', async () => {
        fetchCommitteeSummaryMock.mockResolvedValue(emptySummary);

        renderSection();

        expect(await screen.findByText('risk_committee.no_critical_risks')).toBeInTheDocument();
        expect(screen.getByText('risk_committee.no_vendors_in_scope')).toBeInTheDocument();
        expect(screen.getByText('risk_committee.no_department_exposure_data')).toBeInTheDocument();
        expect(screen.getByText('risk_committee.no_recent_significant_activity')).toBeInTheDocument();
    });

    it('renders populated committee cards and navigates to the vendor schedule target', async () => {
        vi.setSystemTime(new Date('2026-04-26T12:00:00Z'));
        fetchCommitteeSummaryMock.mockResolvedValue(populatedSummary());

        renderSection();

        expect(await screen.findByText('Solvency Stress')).toBeInTheDocument();
        expect(screen.getByText('Capital Planning')).toBeInTheDocument();
        expect(screen.getByText('Ava Owner')).toBeInTheDocument();
        expect(screen.getByText('Claims Cloud')).toBeInTheDocument();
        expect(screen.getByText('4/5')).toBeInTheDocument();
        expect(screen.getByText('Top 1 of 6')).toBeInTheDocument();
        expect(screen.getByText('Top 1 of 7')).toBeInTheDocument();
        expect(screen.getByText('risk_committee.high_risk_vendors')).toBeInTheDocument();
        expect(screen.getByText('Operations')).toBeInTheDocument();
        expect(screen.getByText('Sum of net Risk scores')).toBeInTheDocument();
        expect(screen.getByText('3 Risks')).toBeInTheDocument();
        expect(screen.getByRole('progressbar', { name: 'Operations: 18; 3 Risks' })).toHaveAttribute('aria-valuenow', '18');
        expect(screen.queryByText(/Critical|High/)).not.toBeInTheDocument();
        const activity = screen.getByRole('region', { name: 'sections.recent_activity' });
        expect(activity).toContainElement(screen.getByText('Risk approval'));
        // In jsdom the list fits. Only an overflowing list should add a tab stop.
        expect(activity).toHaveAttribute('tabindex', '-1');
        expect(screen.getByText('3 days ago')).toBeInTheDocument();

        // D1: severity-coloured scores carry their band label (configured thresholds 20/12/6).
        // Risk net score 16 and vendor rating 4/5 are both in the high band.
        expect(screen.getAllByText('risk_levels.high', { selector: '[data-severity="high"]' })).toHaveLength(2);

        expect(screen.getByRole('link', { name: 'risk_committee.view_all_critical_risks' })).toHaveAttribute(
            'href',
            '/risks?filters=' + encodeURIComponent(JSON.stringify({ critical: true })),
        );
        expect(screen.getByRole('link', { name: 'risk_committee.view_all_high_risk_vendors' })).toHaveAttribute(
            'href',
            '/vendors?filters=' + encodeURIComponent(JSON.stringify({ risk_scores: [4, 5] })),
        );
        expect(screen.queryByRole('button')).not.toBeInTheDocument();

        fireEvent.click(screen.getByRole('link', { name: /Claims Cloud/ }));

        expect(screen.getByTestId('location')).toHaveTextContent('/vendors/42?tab=assessments&section=schedule');
    });

    it('does not present a permission-hidden vendor population as zero', async () => {
        fetchCommitteeSummaryMock.mockResolvedValue({
            ...emptySummary,
            critical_vendors_total: null,
            can_view_vendors: false,
        });

        renderSection();

        expect(await screen.findByText('risk_committee.restricted_by_access_scope')).toBeInTheDocument();
        expect(screen.queryByText('risk_committee.no_vendors_in_scope')).not.toBeInTheDocument();
    });

    it('renders committee scores from configured data', async () => {
        const summary = populatedSummary();
        summary.critical_risks[0].net_score = 15;
        fetchCommitteeSummaryMock.mockResolvedValue(summary);

        renderSection();

        expect(await screen.findByText('Solvency Stress')).toBeInTheDocument();
        expect(screen.getByText('15')).toBeInTheDocument();
    });

    it('preserves already-loaded summary cards when a background refetch fails and recovers on Retry', async () => {
        fetchCommitteeSummaryMock
            .mockResolvedValueOnce(populatedSummary())
            .mockRejectedValueOnce(new Error('background refetch failed'))
            .mockResolvedValueOnce(populatedSummary());

        const { queryClient } = renderSection();
        expect(await screen.findByText('Solvency Stress')).toBeInTheDocument();

        await act(async () => {
            await queryClient.refetchQueries({ queryKey: dashboardKeys.committeeSummary() });
        });

        expect(await screen.findByRole('alert')).toHaveTextContent('errors.load_failed');
        expect(screen.getByText('Solvency Stress')).toBeInTheDocument();
        expect(screen.getByText('Claims Cloud')).toBeInTheDocument();

        fireEvent.click(screen.getByRole('button', { name: 'actions.retry' }));

        await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
        expect(screen.getByText('Solvency Stress')).toBeInTheDocument();
    });

    it.each([403, 404])('fails immediately without retrying on HTTP %i even under production retry defaults', async (status) => {
        fetchCommitteeSummaryMock.mockRejectedValue(new ApiClientError({
            status,
            messageKey: status === 403 ? 'errorKeys.forbidden' : 'errorKeys.not_found',
        }));

        const productionRetryClient = createTestQueryClient({
            defaultOptions: { queries: { retry: 1, retryDelay: 0 } },
        });
        renderSection(productionRetryClient);

        if (status === 403) {
            expect(await screen.findByRole('heading', { name: 'access.denied' })).toBeInTheDocument();
            expect(screen.getByText('errors.forbidden')).toBeInTheDocument();
            expect(screen.queryByText('quarterly comparison')).not.toBeInTheDocument();
        } else {
            expect(await screen.findByText('errors.load_failed')).toBeInTheDocument();
        }
        expect(fetchCommitteeSummaryMock).toHaveBeenCalledTimes(1);
    });

    it('hides and clears previously loaded sensitive cards when a background refetch returns HTTP 403', async () => {
        fetchCommitteeSummaryMock
            .mockResolvedValueOnce(populatedSummary())
            .mockRejectedValueOnce(new ApiClientError({
                status: 403,
                messageKey: 'errorKeys.forbidden',
            }))
            .mockRejectedValueOnce(new ApiClientError({
                status: 500,
                messageKey: 'errorKeys.server',
            }));

        const { queryClient } = renderSection();
        expect(await screen.findByText('Solvency Stress')).toBeInTheDocument();
        expect(screen.getByText('Claims Cloud')).toBeInTheDocument();

        await act(async () => {
            await queryClient.refetchQueries({ queryKey: dashboardKeys.committeeSummary() });
        });

        expect(await screen.findByRole('heading', { name: 'access.denied' })).toBeInTheDocument();
        expect(screen.getByText('errors.forbidden')).toBeInTheDocument();
        expect(screen.queryByText('Solvency Stress')).not.toBeInTheDocument();
        expect(screen.queryByText('Claims Cloud')).not.toBeInTheDocument();
        expect(screen.queryByText('quarterly comparison')).not.toBeInTheDocument();
        expect(queryClient.getQueryData(dashboardKeys.committeeSummary())).toBeNull();

        // A later transient HTTP 500 must not resurface cleared sensitive summary cards.
        await act(async () => {
            await queryClient.refetchQueries({ queryKey: dashboardKeys.committeeSummary() });
        });
        expect(await screen.findByText('errors.load_failed')).toBeInTheDocument();
        expect(screen.queryByText('Solvency Stress')).not.toBeInTheDocument();
        expect(screen.queryByText('Claims Cloud')).not.toBeInTheDocument();
    });

    it('clears previously loaded sensitive cards when a background refetch returns HTTP 404', async () => {
        fetchCommitteeSummaryMock
            .mockResolvedValueOnce(populatedSummary())
            .mockRejectedValueOnce(new ApiClientError({
                status: 404,
                messageKey: 'errorKeys.not_found',
            }));

        const { queryClient } = renderSection();
        expect(await screen.findByText('Solvency Stress')).toBeInTheDocument();

        await act(async () => {
            await queryClient.refetchQueries({ queryKey: dashboardKeys.committeeSummary() });
        });

        expect(await screen.findByText('errors.load_failed')).toBeInTheDocument();
        expect(screen.queryByText('Solvency Stress')).not.toBeInTheDocument();
        expect(screen.queryByText('Claims Cloud')).not.toBeInTheDocument();
        expect(queryClient.getQueryData(dashboardKeys.committeeSummary())).toBeNull();
    });

    it('renders a working Retry button on initial HTTP 500 error and recovers to populated cards', async () => {
        fetchCommitteeSummaryMock
            .mockRejectedValueOnce(new ApiClientError({
                status: 500,
                messageKey: 'errorKeys.server',
            }))
            .mockResolvedValueOnce(populatedSummary());

        renderSection();

        expect(await screen.findByText('errors.load_failed')).toBeInTheDocument();
        const retryButton = screen.getByRole('button', { name: 'actions.retry' });
        expect(retryButton).toBeInTheDocument();

        fireEvent.click(retryButton);

        expect(await screen.findByText('Solvency Stress')).toBeInTheDocument();
        expect(screen.getByText('Claims Cloud')).toBeInTheDocument();
        expect(fetchCommitteeSummaryMock).toHaveBeenCalledTimes(2);
    });

    it('retries transient HTTP 500 errors once under production retry defaults', async () => {
        fetchCommitteeSummaryMock.mockRejectedValue(new ApiClientError({
            status: 500,
            messageKey: 'errorKeys.server',
        }));

        const productionRetryClient = createTestQueryClient({
            defaultOptions: { queries: { retry: 1, retryDelay: 0 } },
        });
        renderSection(productionRetryClient);

        expect(await screen.findByText('errors.load_failed')).toBeInTheDocument();
        expect(fetchCommitteeSummaryMock).toHaveBeenCalledTimes(2);
    });
});
