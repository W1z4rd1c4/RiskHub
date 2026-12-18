import { vendorFixture } from './pageFixtures';
import type * as MockvendorLinkApiModule from '@/services/vendorLinkApi';
import type * as MockriskApiModule from '@/services/riskApi';
import type * as MockvendorApiModule from '@/services/vendorApi';
import type * as Actualreactrouterdom from 'react-router-dom';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { renderInRouter as render } from '@test/render';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { FeedbackProvider } from '@/contexts/FeedbackContext';
import i18n from '@/i18n';
import { RiskNewPage } from '@/pages/RiskNewPage';

const mockNavigate = vi.fn();
const mockGetRisks = vi.fn<typeof MockriskApiModule.riskApi.getRisks>();
const mockGetVendor = vi.fn<typeof MockvendorApiModule.vendorApi.getVendor>();
const mockLinkRisk = vi.fn<typeof MockvendorLinkApiModule.vendorLinkApi.linkRisk>();
let mockSearchParams = new URLSearchParams();

vi.mock('react-router-dom', async () => {
    const actual = await vi.importActual<typeof Actualreactrouterdom>('react-router-dom');
    return {
        ...actual,
        useNavigate: () => mockNavigate,
        useSearchParams: () => [mockSearchParams],
    };
});

vi.mock('@/services/vendorLinkApi', () => ({
    vendorLinkApi: {
        linkRisk: (...args: Parameters<typeof mockLinkRisk>) => mockLinkRisk(...args),
    },
}));

vi.mock('@/services/riskApi', () => ({
    riskApi: {
        getRisks: (...args: Parameters<typeof mockGetRisks>) => mockGetRisks(...args),
    },
}));

vi.mock('@/services/vendorApi', () => ({
    vendorApi: {
        getVendor: (...args: Parameters<typeof mockGetVendor>) => mockGetVendor(...args),
    },
}));

vi.mock('@/components/RiskForm', () => ({
    RiskForm: ({
        firstStepBackLabel,
        onCancel,
        onSuccess,
    }: {
        firstStepBackLabel?: string;
        onCancel?: () => void;
        onSuccess?: (riskId: number) => void | Promise<void>;
    }) => (
        <div>
            <div data-testid="risk-back-label">{firstStepBackLabel}</div>
            <button type="button" onClick={() => void onSuccess?.(77)}>submit</button>
            <button type="button" onClick={() => onCancel?.()}>cancel</button>
        </div>
    ),
}));

describe('RiskNewPage vendor context', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        mockSearchParams = new URLSearchParams('vendor_id=12&return_to=%2Fvendors%2F12');
        mockGetRisks.mockResolvedValue({
            items: [],
            total: 0,
            offset: 0,
            limit: 1,
            capabilities: { can_create: true },
        });
        mockGetVendor.mockResolvedValue(vendorFixture({
            id: 12,
            name: 'Vendor Twelve',
            capabilities: { can_create_linked_risk: true },
        }));
        mockLinkRisk.mockResolvedValue({ status: 'linked' });
    });

    it('auto-links a new risk to the vendor and returns to vendor detail', async () => {
        render(<RiskNewPage />, { wrapper: FeedbackProvider });

        expect(await screen.findByTestId('risk-back-label')).toHaveTextContent(/Back to vendor|Zpět na dodavatele/i);

        fireEvent.click(screen.getByRole('button', { name: 'submit' }));

        // linkRisk is called synchronously on submit; navigation follows its
        // resolution, and React commits the toast in a later task than that. Wait
        // for the outcome itself, not only for the call.
        await waitFor(() => {
            expect(mockLinkRisk).toHaveBeenCalledWith(12, 77);
            expect(mockNavigate).toHaveBeenCalledWith('/vendors/12');
            // D9 / FB-01: the vendor-context outcome is a toast, not router state.
            expect(document.querySelector('li[data-tone="success"]')).not.toBeNull();
        });
    });

    it('returns to the vendor with a warning when linking fails after create', async () => {
        mockLinkRisk.mockRejectedValueOnce(new Error('link failed'));

        render(<RiskNewPage />, { wrapper: FeedbackProvider });
        fireEvent.click(await screen.findByRole('button', { name: 'submit' }));

        await waitFor(() => {
            expect(mockNavigate).toHaveBeenCalledWith('/vendors/12');
            // D9 / FB-01: the vendor-context outcome is a toast, not router state.
            expect(document.querySelector('li[data-tone="warning"]')).not.toBeNull();
        });
    });

    it('returns to the vendor with a warning when the link queues for approval', async () => {
        mockLinkRisk.mockResolvedValueOnce({
            status: 'approval_required',
            message: 'Queued for approval', action_type: 'edit', pending_fields: [],
            approval_id: 321,
            proposal_id: 'proposal-321',
            proposal_version: 1,
        });

        render(<RiskNewPage />, { wrapper: FeedbackProvider });
        fireEvent.click(await screen.findByRole('button', { name: 'submit' }));

        await waitFor(() => {
            expect(mockNavigate).toHaveBeenCalledWith('/vendors/12');
            // D9 / FB-01: the vendor-context outcome is a toast, not router state.
            expect(document.querySelector('li[data-tone="warning"]')).not.toBeNull();
        });
    });

    it('hides vendor-context creation when the vendor link capability is false', async () => {
        mockGetVendor.mockResolvedValueOnce(vendorFixture({
            id: 12,
            name: 'Vendor Twelve',
            capabilities: { can_create_linked_risk: false },
        }));

        render(<RiskNewPage />, { wrapper: FeedbackProvider });

        await waitFor(() => expect(mockGetVendor).toHaveBeenCalledWith(12));
        // The label is also absent while the capability check is pending, and the gate's
        // error state is an alert too: wait for the denial heading and text themselves.
        const denial = await screen.findByRole('heading', { name: i18n.t('common:access.denied') });
        expect(denial.closest('[role="alert"]')).toHaveTextContent(i18n.t('common:errors.forbidden'));
        expect(screen.queryByTestId('risk-back-label')).not.toBeInTheDocument();
    });

    it('returns a normal create cancel and direct save to the exact safe Risk list working set', async () => {
        const returnTo = '/risks?q=claims&view=department&page=3#group-heading';
        mockSearchParams = new URLSearchParams({ return_to: returnTo });

        render(<RiskNewPage />, { wrapper: FeedbackProvider });
        await screen.findByRole('button', { name: 'cancel' });
        fireEvent.click(screen.getByRole('button', { name: 'cancel' }));
        expect(mockNavigate).toHaveBeenCalledWith(returnTo);

        mockNavigate.mockClear();
        fireEvent.click(screen.getByRole('button', { name: 'submit' }));
        await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith(
            `/risks/77?return_to=${encodeURIComponent(returnTo)}`,
        ));
    });

    it('invalidates both committee queries on direct Risk creation when a QueryClientProvider is present', async () => {
        const { QueryClientProvider } = await import('@tanstack/react-query');
        const { createTestQueryClient } = await import('@test/queryClient');
        const queryClient = createTestQueryClient();
        const invalidateSpy = vi.spyOn(queryClient, 'invalidateQueries');
        mockSearchParams = new URLSearchParams();

        render(
            <QueryClientProvider client={queryClient}>
                <FeedbackProvider>
                    <RiskNewPage />
                </FeedbackProvider>
            </QueryClientProvider>,
        );
        fireEvent.click(await screen.findByRole('button', { name: 'submit' }));

        await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith('/risks/77?return_to=%2Frisks'));
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['dashboardCommitteeSummary'] });
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['ictRegister', 'committee'] });
    });
});
