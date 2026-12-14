import { vendorFixture } from './pageFixtures';
import type * as MockvendorApiModule from '@/services/vendorApi';
import type * as MockkriApiModule from '@/services/kriApi';
import type * as Actualreactrouterdom from 'react-router-dom';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { KRINewPage } from '@/pages/KRINewPage';
import i18n from '@/i18n';

const mockNavigate = vi.fn();
const mockGetKRIs = vi.fn<typeof MockkriApiModule.kriApi.getKRIs>();
const mockGetVendor = vi.fn<typeof MockvendorApiModule.vendorApi.getVendor>();
let mockSearchParams = new URLSearchParams();

vi.mock('react-router-dom', async () => {
    const actual = await vi.importActual<typeof Actualreactrouterdom>('react-router-dom');
    return {
        ...actual,
        useNavigate: () => mockNavigate,
        useSearchParams: () => [mockSearchParams],
    };
});

vi.mock('@/services/vendorApi', () => ({
    vendorApi: {
        getVendor: (...args: Parameters<typeof mockGetVendor>) => mockGetVendor(...args),
    },
}));

vi.mock('@/services/kriApi', () => ({
    kriApi: {
        getKRIs: (...args: Parameters<typeof mockGetKRIs>) => mockGetKRIs(...args),
    },
}));

vi.mock('@/components/kri-form/KRIFormContainer', () => ({
    KRIFormContainer: ({
        firstStepBackLabel,
        onCancel,
        vendorContext,
    }: {
        firstStepBackLabel?: string;
        onCancel?: () => void;
        vendorContext?: {
            vendorId: number;
            vendorName?: string;
            returnTo: string;
            protectedChangeRequiresApproval?: boolean;
        } | null;
    }) => (
        <div>
            <div data-testid="kri-back-label">{firstStepBackLabel}</div>
            <div data-testid="kri-vendor-id">{vendorContext?.vendorId}</div>
            <div data-testid="kri-vendor-name">{vendorContext?.vendorName}</div>
            <div data-testid="kri-return-to">{vendorContext?.returnTo}</div>
            <div data-testid="kri-vendor-protected">
                {String(vendorContext?.protectedChangeRequiresApproval ?? false)}
            </div>
            <button type="button" onClick={() => onCancel?.()}>
                cancel
            </button>
        </div>
    ),
}));

describe('KRINewPage vendor context', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        mockSearchParams = new URLSearchParams('vendor_id=12&return_to=%2Fvendors%2F12');
        mockGetKRIs.mockResolvedValue({
            items: [],
            total: 0,
            offset: 0,
            limit: 1,
            capabilities: { can_create: true },
        });
        mockGetVendor.mockResolvedValue(vendorFixture({
            id: 12,
            name: 'Vendor Twelve',
            capabilities: { can_create_linked_kri: true },
        }));
    });

    it('passes vendor context and back label through to the KRI form', async () => {
        render(<KRINewPage />);

        expect(await screen.findByTestId('kri-back-label')).toHaveTextContent(/Back to vendor|Zpět na dodavatele/i);
        expect(screen.getByTestId('kri-vendor-id')).toHaveTextContent('12');
        expect(screen.getByTestId('kri-return-to')).toHaveTextContent('/vendors/12');

        await waitFor(() => {
            expect(mockGetVendor).toHaveBeenCalledWith(12);
        });
        await waitFor(() => {
            expect(screen.getByTestId('kri-vendor-name')).toHaveTextContent('Vendor Twelve');
        });
    });

    it('returns to the vendor when the vendor-context cancel action is used', async () => {
        render(<KRINewPage />);
        await waitFor(() => {
            expect(mockGetVendor).toHaveBeenCalledWith(12);
        });

        // The form (and its cancel action) renders only after the capability check resolves.
        fireEvent.click(await screen.findByRole('button', { name: 'cancel' }));

        expect(mockNavigate).toHaveBeenCalledWith('/vendors/12');
    });

    it('passes the protected-change capability through to the KRI form vendor context', async () => {
        mockGetVendor.mockResolvedValueOnce(vendorFixture({
            id: 12,
            name: 'Vendor Twelve',
            capabilities: {
                can_create_linked_kri: true,
                protected_change_requires_approval: true,
            },
        }));

        render(<KRINewPage />);

        await waitFor(() => expect(mockGetVendor).toHaveBeenCalledWith(12));
        await waitFor(() => {
            expect(screen.getByTestId('kri-vendor-protected')).toHaveTextContent('true');
        });
    });

    it('defaults the protected-change capability to false when the vendor does not require approval', async () => {
        render(<KRINewPage />);

        await waitFor(() => expect(mockGetVendor).toHaveBeenCalledWith(12));
        expect(await screen.findByTestId('kri-vendor-protected')).toHaveTextContent('false');
    });

    it('hides vendor-context creation when the vendor link capability is false', async () => {
        mockGetVendor.mockResolvedValueOnce(vendorFixture({
            id: 12,
            name: 'Vendor Twelve',
            capabilities: { can_create_linked_kri: false },
        }));

        render(<KRINewPage />);

        await waitFor(() => expect(mockGetVendor).toHaveBeenCalledWith(12));
        // The label is also absent while the capability check is pending, and the gate's
        // error state is an alert too: wait for the denial heading and text themselves.
        const denial = await screen.findByRole('heading', { name: i18n.t('common:access.denied') });
        expect(denial.closest('[role="alert"]')).toHaveTextContent(i18n.t('common:errors.forbidden'));
        expect(screen.queryByTestId('kri-back-label')).not.toBeInTheDocument();
    });
});
