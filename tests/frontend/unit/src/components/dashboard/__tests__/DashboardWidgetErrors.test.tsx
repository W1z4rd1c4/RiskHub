import { MemoryRouter } from 'react-router-dom';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const getBreachesMock = vi.hoisted(() => vi.fn());
const getOverdueMock = vi.hoisted(() => vi.fn());
const getDueSoonMock = vi.hoisted(() => vi.fn());
const getDepartmentsMock = vi.hoisted(() => vi.fn());

vi.mock('@/i18n/hooks', () => {
    const t = (key: string, fallback?: unknown) => {
        const translations: Record<string, string> = {
            'dashboard:filters.department_load_failed': 'Departments unavailable',
        };
        return translations[key] ?? (typeof fallback === 'string' ? fallback : key);
    };
    return {
        useTranslation: () => ({
            t,
            i18n: { language: 'en' },
        }),
    };
});

vi.mock('@/contexts/DashboardFilterContext', () => {
    const state = {
        filters: {
            departmentId: null,
            riskLevel: 'all',
            controlStatus: null,
            controlForm: null,
        },
        hasActiveFilters: false,
    };

    return {
        useDashboardFilters: () => state,
        useDashboardFilterSelector: (selector: (value: typeof state) => unknown) => selector(state),
        useDashboardFilterMutators: () => ({
            setDepartmentId: vi.fn(),
            setRiskLevel: vi.fn(),
            setControlStatus: vi.fn(),
            setControlForm: vi.fn(),
            resetFilters: vi.fn(),
        }),
    };
});

vi.mock('@/services/kriApi', () => ({
    kriApi: {
        getBreaches: getBreachesMock,
        getOverdue: getOverdueMock,
        getDueSoon: getDueSoonMock,
    },
}));

vi.mock('@/services/lookupApi', () => ({
    lookupApi: {
        getDepartments: getDepartmentsMock,
    },
}));

vi.mock('@/services/logger', () => ({
    logError: vi.fn(),
}));

import { FilterBar } from '@/components/dashboard/FilterBar';
import { KRIBreachWidget } from '@/components/dashboard/KRIBreachWidget';
import { KRIStatusWidget } from '@/components/dashboard/KRIStatusWidget';
import { logError } from '@/services/logger';

describe('dashboard widget error states', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        getBreachesMock.mockResolvedValue([]);
        getOverdueMock.mockResolvedValue([]);
        getDueSoonMock.mockResolvedValue([]);
        getDepartmentsMock.mockResolvedValue([]);
    });

    it('shows a WidgetShell error when breach fetch fails', async () => {
        getBreachesMock.mockRejectedValue(new Error('breach api unavailable'));

        render(
            <MemoryRouter>
                <KRIBreachWidget />
            </MemoryRouter>,
        );

        const breachError = await screen.findByTestId('widget-error');
        expect(breachError).toHaveAttribute('role', 'alert');
        expect(breachError).toHaveTextContent('kri.breaches_load_failed');
        expect(breachError).not.toHaveTextContent('breach api unavailable');
    });

    it('shows a WidgetShell error when status fetch fails', async () => {
        getOverdueMock.mockRejectedValue(new Error('status api unavailable'));

        render(
            <MemoryRouter>
                <KRIStatusWidget />
            </MemoryRouter>,
        );

        const statusError = await screen.findByTestId('widget-error');
        expect(statusError).toHaveAttribute('role', 'alert');
        expect(statusError).toHaveTextContent('kri.status_load_failed');
        expect(statusError).not.toHaveTextContent('status api unavailable');
    });

    it.each([
        ['breach', () => getBreachesMock, () => <KRIBreachWidget />],
        ['status', () => getOverdueMock, () => <KRIStatusWidget />],
    ] as const)('retries the %s widget in place: Retry keeps focus, stays busy, then shows the data (#191)', async (_name, failing, widget) => {
        const user = userEvent.setup({ delay: null });
        let settle: (value: unknown[]) => void = () => undefined;
        failing().mockRejectedValueOnce(new Error('unavailable'));
        failing().mockImplementationOnce(() => new Promise((resolve) => { settle = resolve; }));

        render(<MemoryRouter>{widget()}</MemoryRouter>);

        const error = await screen.findByTestId('widget-error');
        const retry = within(error).getByRole('button', { name: 'actions.retry' });
        retry.focus();
        await user.keyboard('{Enter}');

        // While the retry is in flight the failure stays, with its Retry focused and busy.
        expect(screen.getByTestId('widget-error')).toBe(error);
        expect(retry).toHaveFocus();
        expect(retry).toHaveAttribute('aria-busy', 'true');
        expect(screen.queryByTestId('widget-loading')).not.toBeInTheDocument();

        settle([]);
        await waitFor(() => expect(screen.queryByTestId('widget-error')).not.toBeInTheDocument());
        expect(await screen.findByTestId('widget-empty')).toBeInTheDocument();
    });

    it.each([
        ['breach', 'kri.breaches_load_failed', () => [getBreachesMock], () => [getOverdueMock, getDueSoonMock]],
        ['status', 'kri.status_load_failed', () => [getOverdueMock, getDueSoonMock], () => [getBreachesMock]],
    ] as const)('scopes the %s widget Retry to its own requests: the sibling widget is not refetched (#191, C2-P3)', async (_name, failedTitle, own, sibling) => {
        const user = userEvent.setup({ delay: null });
        own()[0].mockRejectedValueOnce(new Error('unavailable'));

        render(
            <MemoryRouter>
                <KRIBreachWidget />
                <KRIStatusWidget />
            </MemoryRouter>,
        );

        const error = await screen.findByRole('alert');
        expect(error).toHaveTextContent(failedTitle);
        await waitFor(() => expect(screen.getAllByTestId('widget-empty')).toHaveLength(1));
        for (const mock of [...own(), ...sibling()]) expect(mock).toHaveBeenCalledTimes(1);

        await user.click(within(error).getByRole('button', { name: 'actions.retry' }));
        await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
        await waitFor(() => expect(screen.getAllByTestId('widget-empty')).toHaveLength(2));

        for (const mock of own()) expect(mock).toHaveBeenCalledTimes(2);
        for (const mock of sibling()) expect(mock).toHaveBeenCalledTimes(1);
    });

    it('only loads departments while the dashboard offers the filter', async () => {
        const { rerender } = render(<FilterBar canUseDepartmentFilter={false} />);
        expect(getDepartmentsMock).not.toHaveBeenCalled();

        let rejectLookup!: (error: Error) => void;
        const lookup = new Promise<never>((_, reject) => { rejectLookup = reject; });
        getDepartmentsMock.mockReturnValueOnce(lookup);
        rerender(<FilterBar canUseDepartmentFilter />);
        expect(getDepartmentsMock).toHaveBeenCalledTimes(1);
        rerender(<FilterBar canUseDepartmentFilter={false} />);
        await act(async () => {
            rejectLookup(new Error('late response'));
            await expect(lookup).rejects.toThrow('late response');
        });
        expect(logError).not.toHaveBeenCalled();
        expect(getDepartmentsMock).toHaveBeenCalledTimes(1);
    });

    it('shows a non-blocking department filter error when departments cannot load', async () => {
        getDepartmentsMock.mockRejectedValue(new Error('department api unavailable'));

        render(<FilterBar canUseDepartmentFilter />);

        await waitFor(() => expect(getDepartmentsMock).toHaveBeenCalled());
        await userEvent.click(screen.getByRole('button', { name: /dashboard:filters.title/i }));

        expect(await screen.findByTestId('department-filter-error')).toHaveTextContent('Departments unavailable');
        expect(screen.getByText('dashboard:filters.risk_level')).toBeInTheDocument();
    });
});
