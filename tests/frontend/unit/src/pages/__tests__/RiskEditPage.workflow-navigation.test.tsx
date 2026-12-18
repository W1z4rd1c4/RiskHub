import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter, useLocation } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApprovalQueuedNotice } from '@/components/approvals/ApprovalQueuedNotice';
import { entityDetailQueryKey } from '@/lib/queryKeys/detail';
import { RiskEditPage } from '@/pages/RiskEditPage';
import { lookupApi } from '@/services/lookupApi';
import { riskApi } from '@/services/riskApi';
import { riskHubApi } from '@/services/riskHubApi';
import type { Risk } from '@/types/risk';
import { createTestQueryClient } from '@test/queryClient';

const risk = {
    id: 10,
    name: 'Operational resilience risk',
    process: 'Payments',
    subprocess: 'Settlement',
    risk_type: 'operational',
    category: 'Operations',
    description: 'A valid risk used for edit workflow navigation.',
    status: 'active',
    department_id: 2,
    owner_id: 3,
    gross_probability: 3,
    gross_impact: 3,
    net_probability: 2,
    net_impact: 2,
    capabilities: { can_update: true },
} as Risk;

function LocationProbe() {
    const location = useLocation();
    return <output data-testid="location">{`${location.pathname}${location.search}${location.hash}`}</output>;
}

function renderRiskEdit(returnTo: string, preloadedRisk?: Risk) {
    const queryClient = createTestQueryClient();
    if (preloadedRisk) {
        queryClient.setQueryData(entityDetailQueryKey('risk', undefined, preloadedRisk.id), preloadedRisk);
    }
    const router = createMemoryRouter([
        { path: '/risks/:id/edit', element: <><RiskEditPage /><LocationProbe /></> },
        { path: '/risks/:id', element: <><ApprovalQueuedNotice /><LocationProbe /></> },
    ], { initialEntries: [`/risks/10/edit?return_to=${encodeURIComponent(returnTo)}`] });
    return {
        queryClient,
        ...render(
            <QueryClientProvider client={queryClient}>
                <RouterProvider router={router} />
            </QueryClientProvider>,
        ),
    };
}

async function submitEdit() {
    const user = userEvent.setup({ delay: null });
    await user.click(await screen.findByTestId('risk-form-next-button'));
    await user.click(screen.getByTestId('risk-form-next-button'));
    await user.click(screen.getByTestId('risk-form-submit-button'));
}

describe('RiskEditPage workflow navigation', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.spyOn(riskApi, 'getRisk').mockResolvedValue(risk);
        vi.spyOn(riskApi, 'getRisks').mockResolvedValue({
            items: [], total: 0, offset: 0, limit: 100,
        });
        vi.spyOn(riskApi, 'updateRisk').mockResolvedValue(risk);
        vi.spyOn(lookupApi, 'getRiskOwners').mockResolvedValue([{
            id: 3,
            name: 'Risk Owner',
            email: 'owner@riskhub.test',
            role_name: 'risk_manager',
            department_id: 2,
        }]);
        vi.spyOn(lookupApi, 'getDepartments').mockResolvedValue([{
            id: 2,
            name: 'Operations',
            code: 'OPS', user_count: 0, risk_count: 0, high_risk_count: 0,
            control_count: 0, kri_count: 0, breaching_kri_count: 0, total_net_score: 0,
        }]);
        vi.spyOn(riskHubApi, 'getPublicRiskTypes').mockResolvedValue([{
            code: 'operational',
            display_name: 'Operational',
            color: '#3b82f6',
            icon: null,
            sort_order: 1,
        }]);
        vi.spyOn(riskHubApi, 'getConfigValue').mockResolvedValue({ key: 'risk_threshold', value: 10, value_type: 'number' });
    });

    it('returns an immediately saved edit to detail with the validated list working set', async () => {
        const returnTo = '/risks?q=payments&page=4#group-heading';
        renderRiskEdit(returnTo);

        await submitEdit();

        await waitFor(() => {
            expect(screen.getByTestId('location')).toHaveTextContent(
                `/risks/10?return_to=${encodeURIComponent(returnTo)}`,
            );
        });
    });

    it('reuses the shared risk detail cache on edit and updates and invalidates it on direct save', async () => {
        const returnTo = '/risks';
        const updatedRisk: Risk = {
            ...risk,
            name: 'Updated resilience risk',
        };
        vi.mocked(riskApi).updateRisk.mockResolvedValueOnce(updatedRisk);

        const { queryClient } = renderRiskEdit(returnTo, risk);
        const invalidateSpy = vi.spyOn(queryClient, 'invalidateQueries');
        await screen.findByTestId('risk-form-next-button');
        expect(vi.spyOn(riskApi, 'getRisk')).not.toHaveBeenCalled();

        await submitEdit();

        await waitFor(() => {
            expect(screen.getByTestId('location')).toHaveTextContent('/risks/10');
        });
        const detailKey = entityDetailQueryKey('risk', undefined, 10);
        expect(queryClient.getQueryData<Risk>(detailKey)?.name).toBe('Updated resilience risk');
        expect(queryClient.getQueryState(detailKey)?.isInvalidated).toBe(true);
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['dashboardCommitteeSummary'] });
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['ictRegister', 'committee'] });
    });

    it('returns an approval-queued edit to the risk with the pending notice and the validated list working set (D12)', async () => {
        const returnTo = '/risks?q=payments&page=4#group-heading';
        vi.mocked(riskApi).updateRisk.mockResolvedValueOnce({
            status: 'approval_required',
            approval_id: 88,
            action_type: 'edit',
            pending_fields: [],
            message: 'Queued for approval',
        });
        renderRiskEdit(returnTo);

        await submitEdit();

        const notice = await screen.findByTestId('approval-queued-notice');
        expect(notice.querySelector('a')).toHaveAttribute('href', '/approvals?tab=mine&approvalId=88');
        expect(screen.getByTestId('location')).toHaveTextContent(
            `/risks/10?return_to=${encodeURIComponent(returnTo)}`,
        );
    });
});
