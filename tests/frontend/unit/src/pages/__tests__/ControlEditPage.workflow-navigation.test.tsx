import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { FeedbackProvider } from '@/contexts/FeedbackContext';
import { entityDetailQueryKey } from '@/lib/queryKeys/detail';
import { ControlEditPage } from '@/pages/ControlEditPage';
import { ApiClientError } from '@/services/apiClient';
import { controlApi } from '@/services/controlApi';
import { lookupApi } from '@/services/lookupApi';
import { riskApi } from '@/services/riskApi';
import type { Control } from '@/types/control';
import { createTestQueryClient } from '@test/queryClient';

const control: Control = {
    id: 10,
    name: 'Payment reconciliation',
    description: 'Reconcile payment batches.',
    control_owner_id: 5,
    department_id: 2,
    process_owner_position: 'Payments lead',
    data_source: 'Payment ledger',
    methodology_reference: 'CTRL-PAY-01',
    control_form: 'manual',
    frequency: 'monthly',
    risk_level: 3,
    status: 'active',
    is_archived: false,
    created_at: '2026-08-30T00:00:00Z',
    updated_at: '2026-08-30T00:00:00Z',
    capabilities: {
        can_update: true,
        can_link_risk: true,
    } as Control['capabilities'],
};

function DetailProbe() {
    const location = useLocation();
    return <output data-testid="location">{`${location.pathname}${location.search}${location.hash}`}</output>;
}

describe('ControlEditPage workflow navigation', () => {
    beforeEach(() => {
        vi.spyOn(controlApi, 'getControl').mockResolvedValue(control);
        vi.spyOn(controlApi, 'updateControl').mockResolvedValue(control);
        vi.spyOn(controlApi, 'linkRisk').mockRejectedValue(new Error('link failed'));
        vi.spyOn(lookupApi, 'getControlOwners').mockResolvedValue([]);
        vi.spyOn(lookupApi, 'getDepartments').mockResolvedValue([]);
        vi.spyOn(riskApi, 'getRisks').mockResolvedValue({
            items: [{
                id: 91,
                risk_id_code: 'R-091',
                name: 'Payment interruption',
                process: 'Payments',
                category: 'Operations',
                description: 'Payment processing may stop.',
                risk_type: 'operational',
                gross_probability: 3,
                gross_impact: 3,
                gross_score: 9,
                net_score: 4,
                status: 'active',
                is_priority: false,
                is_archived: false,
            }],
            total: 1,
            offset: 0,
            limit: 100,
        });
    });

    afterEach(() => {
        vi.restoreAllMocks();
    });

    it('raises the partial-link warning toast and keeps the exact list context after a direct edit save', async () => {
        const returnTo = '/controls?q=payments&page=3#group-heading';
        const router = createMemoryRouter([
            { path: '/controls/:id/edit', element: <ControlEditPage /> },
            { path: '/controls/:id', element: <DetailProbe /> },
        ], { initialEntries: [`/controls/10/edit?return_to=${encodeURIComponent(returnTo)}`] });
        render(
            <QueryClientProvider client={createTestQueryClient()}>
                <FeedbackProvider>
                    <RouterProvider router={router} />
                </FeedbackProvider>
            </QueryClientProvider>,
        );

        const user = userEvent.setup({ delay: null });
        await screen.findByTestId('control-form-lookups-ready');
        await user.click(screen.getByRole('button', { name: /link.*risk/i }));
        await user.click(await screen.findByRole('button', { name: /payment interruption/i }));
        await user.click(screen.getByRole('button', { name: /edit control/i }));

        expect(await screen.findByTestId('location')).toHaveTextContent(
            `/controls/10?return_to=${encodeURIComponent(returnTo)}`,
        );
        // D9 / FB-01: the partial outcome is a warning toast, not a router-state flash.
        const toast = screen.getByText('Control updated, but linking the selected risk failed.').closest('li');
        expect(toast).toHaveAttribute('data-tone', 'warning');
    });

    it('updates and invalidates the cached control detail on direct save before navigating back', async () => {
        const updatedControl: Control = {
            ...control,
            name: 'Updated payment reconciliation',
        };
        vi.spyOn(controlApi, 'updateControl').mockResolvedValueOnce(updatedControl);
        const queryClient = createTestQueryClient();
        const invalidateSpy = vi.spyOn(queryClient, 'invalidateQueries');
        const router = createMemoryRouter([
            { path: '/controls/:id/edit', element: <ControlEditPage /> },
            { path: '/controls/:id', element: <DetailProbe /> },
        ], { initialEntries: ['/controls/10/edit'] });
        render(
            <QueryClientProvider client={queryClient}>
                <FeedbackProvider>
                    <RouterProvider router={router} />
                </FeedbackProvider>
            </QueryClientProvider>,
        );

        const user = userEvent.setup({ delay: null });
        await screen.findByTestId('control-form-lookups-ready');
        await user.click(screen.getByRole('button', { name: /link.*risk/i }));
        await user.click(screen.getByRole('button', { name: /edit control/i }));

        expect(await screen.findByTestId('location')).toHaveTextContent('/controls/10');
        const detailKey = entityDetailQueryKey('control', undefined, 10);
        expect(queryClient.getQueryData<Control>(detailKey)?.name).toBe('Updated payment reconciliation');
        expect(queryClient.getQueryState(detailKey)?.isInvalidated).toBe(true);
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['dashboardCommitteeSummary'] });
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['ictRegister', 'committee'] });
    });

    it('keeps a failed edit load on its exact URL and retries only that record', async () => {
        const returnTo = '/controls?q=payments&page=3#group-heading';
        const editUrl = `/controls/10/edit?return_to=${encodeURIComponent(returnTo)}`;
        const failure = new ApiClientError({
            status: 500,
            messageKey: 'errorKeys.server',
            rawMessage: 'Payment reconciliation must not leak from the server response',
        });
        vi.spyOn(controlApi, 'getControl')
            .mockRejectedValueOnce(failure)
            .mockRejectedValueOnce(failure)
            .mockResolvedValueOnce(control);
        const router = createMemoryRouter([
            { path: '/controls/:id/edit', element: <><ControlEditPage /><DetailProbe /></> },
            { path: '/controls/:id', element: <DetailProbe /> },
        ], { initialEntries: [editUrl] });

        render(
            <QueryClientProvider client={createTestQueryClient({ defaultOptions: { queries: { retryDelay: 0 } } })}>
                <RouterProvider router={router} />
            </QueryClientProvider>,
        );

        const alert = await screen.findByRole('alert');
        expect(alert).toHaveTextContent('Record unavailable');
        expect(alert).not.toHaveTextContent('Payment reconciliation');
        expect(screen.getByTestId('location')).toHaveTextContent(editUrl);

        await userEvent.click(screen.getByRole('button', { name: 'Retry' }));

        await screen.findByTestId('control-form-lookups-ready');
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
        expect(screen.getByTestId('location')).toHaveTextContent(editUrl);
    });

    it('returns from a failed edit load to the exact safe register working set', async () => {
        const returnTo = '/controls?q=payments&page=3#group-heading';
        vi.spyOn(controlApi, 'getControl').mockRejectedValueOnce(
            new ApiClientError({ status: 404, messageKey: 'errorKeys.not_found' }),
        );
        const router = createMemoryRouter([
            { path: '/controls/:id/edit', element: <><ControlEditPage /><DetailProbe /></> },
            { path: '/controls', element: <DetailProbe /> },
        ], { initialEntries: [`/controls/10/edit?return_to=${encodeURIComponent(returnTo)}`] });

        render(
            <QueryClientProvider client={createTestQueryClient()}>
                <RouterProvider router={router} />
            </QueryClientProvider>,
        );

        await screen.findByRole('heading', { name: /record unavailable/i });
        await userEvent.click(screen.getByRole('button', { name: 'Back to catalog' }));

        expect(await screen.findByTestId('location')).toHaveTextContent(returnTo);
    });

    it('offers only safe Back navigation for a malformed route id', async () => {
        const returnTo = '/controls?q=payments&page=3#group-heading';
        const router = createMemoryRouter([
            { path: '/controls/:id/edit', element: <><ControlEditPage /><DetailProbe /></> },
            { path: '/controls', element: <DetailProbe /> },
        ], { initialEntries: [`/controls/13junk/edit?return_to=${encodeURIComponent(returnTo)}`] });

        render(
            <QueryClientProvider client={createTestQueryClient()}>
                <RouterProvider router={router} />
            </QueryClientProvider>,
        );

        await screen.findByRole('heading', { name: /record unavailable/i });
        expect(vi.spyOn(controlApi, 'getControl')).not.toHaveBeenCalled();
        expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();

        await userEvent.click(screen.getByRole('button', { name: 'Back to catalog' }));
        expect(await screen.findByTestId('location')).toHaveTextContent(returnTo);
    });
});
