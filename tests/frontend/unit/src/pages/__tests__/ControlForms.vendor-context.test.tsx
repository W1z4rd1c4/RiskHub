import { vendorFixture } from './pageFixtures';
import type * as MockvendorLinkApiModule from '@/services/vendorLinkApi';
import type * as MockcontrolApiModule from '@/services/controlApi';
import type * as MockvendorApiModule from '@/services/vendorApi';
import type * as Actualreactrouterdom from 'react-router-dom';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { renderInRouter as render } from '@test/render';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { FeedbackProvider } from '@/contexts/FeedbackContext';
import i18n from '@/i18n';
import { ControlNewPage } from '@/pages/ControlNewPage';

const mockNavigate = vi.fn();
const mockGetControls = vi.fn<typeof MockcontrolApiModule.controlApi.getControls>();
const mockGetVendor = vi.fn<typeof MockvendorApiModule.vendorApi.getVendor>();
const mockLinkControl = vi.fn<typeof MockvendorLinkApiModule.vendorLinkApi.linkControl>();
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
        linkControl: (...args: Parameters<typeof mockLinkControl>) => mockLinkControl(...args),
    },
}));

vi.mock('@/services/controlApi', () => ({
    controlApi: {
        getControls: (...args: Parameters<typeof mockGetControls>) => mockGetControls(...args),
    },
}));

vi.mock('@/services/vendorApi', () => ({
    vendorApi: {
        getVendor: (...args: Parameters<typeof mockGetVendor>) => mockGetVendor(...args),
    },
}));

vi.mock('@/components/control-form/ControlFormContainer', () => ({
    ControlForm: ({
        allowRiskLinking,
        firstStepBackLabel,
        onCancel,
        onSuccess,
    }: {
        allowRiskLinking?: boolean;
        firstStepBackLabel?: string;
        onCancel?: () => void;
        onSuccess?: (controlId: number, acceptNavigation?: () => void) => void | Promise<void>;
    }) => (
        <div data-allow-risk-linking={String(allowRiskLinking)}>
            <div data-testid="control-back-label">{firstStepBackLabel}</div>
            <button type="button" onClick={() => void onSuccess?.(88)}>submit</button>
            <button type="button" onClick={() => onCancel?.()}>cancel</button>
        </div>
    ),
}));

describe('ControlNewPage vendor context', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        mockSearchParams = new URLSearchParams('vendor_id=12&return_to=%2Fvendors%2F12');
        mockGetControls.mockResolvedValue({
            items: [],
            total: 0,
            offset: 0,
            limit: 1,
            capabilities: { can_create: true },
        });
        mockGetVendor.mockResolvedValue(vendorFixture({
            id: 12,
            name: 'Vendor Twelve',
            capabilities: { can_create_linked_control: true },
        }));
        mockLinkControl.mockResolvedValue({ status: 'linked' });
    });

    it('auto-links a new control to the vendor and returns to vendor detail', async () => {
        render(<ControlNewPage />, { wrapper: FeedbackProvider });

        expect(await screen.findByTestId('control-back-label')).toHaveTextContent(/Back to vendor|Zpět na dodavatele/i);
        expect(screen.getByTestId('control-back-label').parentElement).toHaveAttribute(
            'data-allow-risk-linking',
            'false',
        );

        fireEvent.click(screen.getByRole('button', { name: 'submit' }));

        // linkControl is called synchronously on submit; navigation follows its
        // resolution, and React commits the toast in a later task than that. Wait
        // for the outcome itself, not only for the call.
        await waitFor(() => {
            expect(mockLinkControl).toHaveBeenCalledWith(12, 88);
            expect(mockNavigate).toHaveBeenCalledWith('/vendors/12');
            // D9 / FB-01: the vendor-context outcome is a toast, not router state.
            expect(document.querySelector('li[data-tone="success"]')).not.toBeNull();
        });
    });

    it('returns to the vendor with a warning when the link queues for approval', async () => {
        mockLinkControl.mockResolvedValueOnce({
            status: 'approval_required',
            message: 'Queued for approval', action_type: 'edit', pending_fields: [],
            approval_id: 321,
            proposal_id: 'proposal-321',
            proposal_version: 1,
        });

        render(<ControlNewPage />, { wrapper: FeedbackProvider });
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
            capabilities: { can_create_linked_control: false },
        }));

        render(<ControlNewPage />, { wrapper: FeedbackProvider });

        await waitFor(() => expect(mockGetVendor).toHaveBeenCalledWith(12));
        // The label is also absent while the capability check is pending, and the gate's
        // error state is an alert too: wait for the denial heading and text themselves.
        const denial = await screen.findByRole('heading', { name: i18n.t('common:access.denied') });
        expect(denial.closest('[role="alert"]')).toHaveTextContent(i18n.t('common:errors.forbidden'));
        expect(screen.queryByTestId('control-back-label')).not.toBeInTheDocument();
    });

    it('preserves the exact list context after normal create (partial-link warning is a form toast)', async () => {
        const returnTo = '/controls?q=payments&page=3#group-heading';
        mockSearchParams = new URLSearchParams({ return_to: returnTo });

        render(<ControlNewPage />, { wrapper: FeedbackProvider });
        fireEvent.click(await screen.findByRole('button', { name: 'submit' }));

        expect(mockNavigate).toHaveBeenCalledWith(`/controls/88?return_to=${encodeURIComponent(returnTo)}`);
    });

    it('invalidates both committee queries on direct Control creation when a QueryClientProvider is present', async () => {
        const { QueryClientProvider } = await import('@tanstack/react-query');
        const { createTestQueryClient } = await import('@test/queryClient');
        const queryClient = createTestQueryClient();
        const invalidateSpy = vi.spyOn(queryClient, 'invalidateQueries');
        mockSearchParams = new URLSearchParams();

        render(
            <QueryClientProvider client={queryClient}>
                <FeedbackProvider>
                    <ControlNewPage />
                </FeedbackProvider>
            </QueryClientProvider>,
        );
        fireEvent.click(await screen.findByRole('button', { name: 'submit' }));

        await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith('/controls/88?return_to=%2Fcontrols'));
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['dashboardCommitteeSummary'] });
        expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['ictRegister', 'committee'] });
    });
});
