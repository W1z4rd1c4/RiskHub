import type * as HooksModule from '@/i18n/hooks';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import { KRIDetailHistoryTab } from '@/components/kris/KRIDetailHistoryTab';
import { KRIDetailOverviewTab } from '@/components/kris/KRIDetailOverviewTab';
const functionMatcher: unknown = expect.any(Function);


const trendChartMock = vi.fn();
const gaugeMock = vi.fn();
const timelineMock = vi.fn();

vi.mock('@/components/history', () => ({
    HistoryTimeline: (props: { onItemAction?: (item: unknown) => void; actionLabel?: string }) => {
        timelineMock(props);
        return (
            <div>
                timeline
                {props.onItemAction && <button type="button">{props.actionLabel}</button>}
            </div>
        );
    },
    HistoryComparisonPanel: () => <div>comparison</div>,
    HistoryTrendChart: (props: unknown) => {
        trendChartMock(props);
        return <div>trend chart</div>;
    },
}));

vi.mock('@/components/ui/MetricGaugeSvg', () => ({
    MetricGaugeSvg: (props: unknown) => {
        gaugeMock(props);
        return <div>gauge</div>;
    },
}));

vi.mock('@/i18n/hooks', async (importOriginal) => ({
    // `useFormat` stays real (en in tests); only `useTranslation` is stubbed.
    ...(await importOriginal<typeof HooksModule>()),
    useTranslation: () => ({
        t: (key: string, fallback?: string | { ns?: string }) => typeof fallback === 'string' ? fallback : key,
        i18n: { language: 'en' },
    }),
}));

vi.mock('@/i18n/formatters', () => ({
    formatDateValue: (value: string) => value,
    formatMetricNumberValue: (value: number) => String(value),
}));

vi.mock('@/lib/monitoringStatus', () => ({
    getKriMonitoringMeta: () => ({
        gaugeToneClassName: 'text-success-text',
        textClassName: 'text-emerald-500',
    }),
}));

describe('KRI detail visuals', () => {
    it('preserves below-limit history statuses in trend data', () => {
        render(
            <KRIDetailHistoryTab
                page={1}
                onPageChange={vi.fn()}
                history={[
                    {
                        id: 1,
                        kri_id: 10,
                        period_start: '2026-01-01',
                        period_end: '2026-01-31',
                        recorded_at: '2026-02-01T00:00:00Z',
                        value: 4,
                        lower_limit: 5,
                        upper_limit: 10,
                        unit: '%',
                        breach_status: 'below',
                    },
                ]}
                historyTotal={1}
                isLoadingHistory={false}
                lowerLimit={5}
                upperLimit={10}
                unit="%"
                onSelectEntry={vi.fn()}
                canRequestCorrection
                outcome={{ kind: 'content', isRefreshing: false }}
                onRetry={vi.fn()}
            />
        );

        // #191: the history sections render in place at full opacity, with no entrance offset.
        const historyCards = document.querySelectorAll<HTMLElement>('[data-slot="card"]');
        expect(historyCards).toHaveLength(3);
        for (const card of historyCards) {
            expect(card.style.opacity).toBe('');
            expect(card.style.transform).toBe('');
        }
        expect(screen.getByText('trend chart')).toBeInTheDocument();
        expect(trendChartMock).toHaveBeenCalledWith(expect.objectContaining({
            data: [expect.objectContaining({ status: 'below' })],
        }));
    });

    it('uses history capabilities to hide or show correction actions', () => {
        const baseProps = {
            page: 1,
            onPageChange: vi.fn(),
            history: [
                {
                    id: 1,
                    kri_id: 10,
                    period_start: '2026-01-01',
                    period_end: '2026-01-31',
                    recorded_at: '2026-02-01T00:00:00Z',
                    value: 4,
                    lower_limit: 5,
                    upper_limit: 10,
                    unit: '%',
                    breach_status: 'below' as const,
                },
            ],
            historyTotal: 1,
            isLoadingHistory: false,
            lowerLimit: 5,
            upperLimit: 10,
            unit: '%',
            onSelectEntry: vi.fn(),
            outcome: { kind: 'content' as const, isRefreshing: false },
            onRetry: vi.fn(),
        };

        const { rerender } = render(<KRIDetailHistoryTab {...baseProps} canRequestCorrection={false} />);

        expect(screen.queryByRole('button', { name: 'history_edit.request_correction' })).not.toBeInTheDocument();
        expect(timelineMock).toHaveBeenLastCalledWith(expect.objectContaining({ onItemAction: undefined }));

        rerender(<KRIDetailHistoryTab {...baseProps} canRequestCorrection />);

        expect(screen.getByRole('button', { name: 'history_edit.request_correction' })).toBeInTheDocument();
        expect(timelineMock).toHaveBeenLastCalledWith(expect.objectContaining({
            onItemAction: functionMatcher,
        }));
    });

    it('normalizes the overview gauge across the lower and upper bounds', () => {
        render(
            <KRIDetailOverviewTab
                kri={{
                    id: 1,
                    risk_id: 2,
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
                }}
                linkedRisk={null}
                linkedRiskOutcome={{ kind: 'empty', isRefreshing: false }}
                onRetryLinkedRisk={vi.fn()}
                dueDate={null}
                formatNumber={(value) => String(value)}
            />
        );

        // #191: the overview sections render in place at full opacity, with no entrance offset.
        const overviewCards = document.querySelectorAll<HTMLElement>('[data-slot="card"]');
        expect(overviewCards).toHaveLength(4);
        for (const card of overviewCards) {
            expect(card.style.opacity).toBe('');
            expect(card.style.transform).toBe('');
        }
        expect(screen.getByText('gauge')).toBeInTheDocument();
        expect(gaugeMock).toHaveBeenCalledWith(expect.objectContaining({
            valuePct: 50,
            zones: [expect.objectContaining({ startPct: 0, endPct: 100 })],
        }));
    });

    it('exposes the linked risk as a native link with its destination', () => {
        render(
            <MemoryRouter>
                <KRIDetailOverviewTab
                    kri={{
                        id: 1,
                        risk_id: 2,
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
                    }}
                    linkedRisk={{
                        id: 42,
                        name: 'Cloud concentration risk',
                        description: 'Concentration in one cloud provider',
                        process: 'ICT operations',
                    } as never}
                    linkedRiskOutcome={{ kind: 'content', isRefreshing: false }}
                    onRetryLinkedRisk={vi.fn()}
                    dueDate={null}
                    formatNumber={(value) => String(value)}
                />
            </MemoryRouter>
        );

        const riskLink = screen.getByRole('link', { name: /Cloud concentration risk/i });
        expect(riskLink).toHaveAttribute('href', '/risks/42');
        // The shared keyboard-focus recipe; the rendered ring is measured in the browser specs.
        expect(riskLink).toHaveClass('focus-ring');
        riskLink.focus();
        expect(riskLink).toHaveFocus();
        expect(screen.queryByRole('button', { name: /Cloud concentration risk/i })).not.toBeInTheDocument();
    });
});
