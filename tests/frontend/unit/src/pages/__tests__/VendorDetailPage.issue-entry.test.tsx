import { vendorFixture } from './pageFixtures';
import type * as MockvendorApiModule from '@/services/vendorApi';
import type * as MockapprovalsApiModule from '@/services/approvalsApi';
import type * as Actualreactrouterdom from 'react-router-dom';
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { VendorDetailPage } from '@/pages/VendorDetailPage';
import { ApiClientError } from '@/services/apiClient';
import { applyBootstrappedSession } from '@/services/session';
import { mockAuthUser } from '@test/mocks/handlers';
import { renderInRouter as render } from '@test/render';

const mockNavigate = vi.fn();
const mockGetVendor = vi.fn<typeof MockvendorApiModule.vendorApi.getVendor>();
const mockArchiveVendor = vi.fn<typeof MockvendorApiModule.vendorApi.archiveVendor>();
const mockCancelApproval = vi.fn<typeof MockapprovalsApiModule.approvalsApi.cancel>();
let canIssueWrite = true;
let mockLocation = { pathname: '/vendors/31', search: '', hash: '', state: null as null | object };

vi.mock('react-router-dom', async () => {
    const actual = await vi.importActual<typeof Actualreactrouterdom>('react-router-dom');
    return {
        ...actual,
        useParams: () => ({ id: '31' }),
        useNavigate: () => mockNavigate,
        useLocation: () => mockLocation,
    };
});

vi.mock('@/contexts/AuthContext', () => ({
    useAuth: () => ({
        isLoading: false,
        user: { id: 2 },
        hasPermission: (resource: string, action: string) => {
            if (resource === 'issues' && action === 'write') {
                return canIssueWrite;
            }
            return true;
        },
    }),
}));


vi.mock('@/services/vendorApi', () => ({
    vendorApi: {
        deleteVendor: vi.fn(),
        archiveVendor: (...args: Parameters<typeof mockArchiveVendor>) => mockArchiveVendor(...args),
        getVendor: (...args: Parameters<typeof mockGetVendor>) => mockGetVendor(...args),
        restoreVendor: vi.fn(),
    },
}));

vi.mock('@/services/approvalsApi', () => ({
    approvalsApi: {
        cancel: (...args: Parameters<typeof mockCancelApproval>) => mockCancelApproval(...args),
    },
}));

vi.mock('@/components/vendors/VendorLinkedRisksTab', () => ({ VendorLinkedRisksTab: () => <div id="vendor-linked-risks">Linked risks tab</div> }));
vi.mock('@/components/vendors/VendorLinkedControlsTab', () => ({ VendorLinkedControlsTab: () => <div>Linked controls tab</div> }));
vi.mock('@/pages/vendors/VendorOverviewTab', () => ({
    VendorOverviewTab: () => (
        <div>
            <div>Overview tab</div>
            <div id="vendor-linked-kris" data-testid="vendor-linked-kris-target" />
            <div id="vendor-linked-controls" />
        </div>
    ),
}));

vi.mock('@/pages/vendors/VendorFormView', () => ({
    VendorFormView: ({
        vendor,
        onSaved,
    }: {
        vendor?: ReturnType<typeof vendorFixture>;
        onSaved: (saved: ReturnType<typeof vendorFixture>) => void;
    }) => (
        <button
            type="button"
            onClick={() => vendor && onSaved({ ...vendor, name: 'Atlas Cloud Updated' })}
        >
            Save vendor edit
        </button>
    ),
}));

vi.mock('@/components/issues/IssueQuickCreateModal', () => ({
    IssueQuickCreateModal: ({
        isOpen,
        contextEntityLabel,
    }: {
        isOpen: boolean;
        contextEntityLabel: string;
    }) => (isOpen ? <div data-testid="issue-modal-context">{contextEntityLabel}</div> : null),
}));

describe('VendorDetailPage issue entry', () => {
    beforeEach(() => {
        applyBootstrappedSession({ token: 'vendor-detail-test', user: { ...mockAuthUser, id: 2 } });
        vi.clearAllMocks();
        canIssueWrite = true;
        mockLocation = { pathname: '/vendors/31', search: '', hash: '', state: null };
        mockGetVendor.mockImplementation(() => Promise.resolve((vendorFixture({
            id: 31,
            name: 'Atlas Cloud Services',
            vendor_type: 'ict',
            legal_name: 'Atlas Cloud Services LLC',
            registration_id: 'REG-123',
            country: 'CZ',
            website: 'https://atlas.example.com',
            description: 'Cloud hosting partner for platform workloads.',
            department_name: 'IT',
            outsourcing_owner_name: 'Anna Kowalski',
            outsourcing_owner_user_id: 2,
            process: 'Infrastructure',
            subprocess: 'Hosting',
            risk_score_1_5: 3,
            supports_important_core_insurance_function: true,
            dora_relevant: true,
            is_significant_vendor: false,
            capabilities: {
                protected_change_requires_approval: true,
                can_archive: true,
                can_restore: false,
                can_create_issue: canIssueWrite,
            },
        }))));
    });

    it.each([
        { owner: 2, canUpdate: false },
        { owner: 7, canUpdate: true },
    ])('follows can_update=$canUpdate even when the owner is $owner', async ({ owner, canUpdate }) => {
        mockGetVendor.mockResolvedValueOnce(vendorFixture({
            id: 31,
            name: 'Atlas Cloud Services',
            outsourcing_owner_user_id: owner,
            capabilities: { can_update: canUpdate },
        }));

        render(<VendorDetailPage />);

        await screen.findByRole('heading', { level: 1, name: 'Atlas Cloud Services' });
        const edit = screen.queryByRole('button', { name: 'Edit vendor' });
        if (canUpdate) expect(edit).toBeVisible();
        else expect(edit).not.toBeInTheDocument();
    });

    it('shows create-issue action and opens contextual modal with vendor name', async () => {
        render(<VendorDetailPage />);

        await screen.findByRole('heading', { level: 1, name: 'Atlas Cloud Services' });
        expect(screen.getByText('Overview tab')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Archive' })).toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: 'New issue' }));

        expect(screen.getByTestId('issue-modal-context')).toHaveTextContent('Atlas Cloud Services');
        expect(screen.queryByText('#31')).not.toBeInTheDocument();
    });

    it('hides create-issue action when user lacks issues:write', async () => {
        canIssueWrite = false;
        render(<VendorDetailPage />);

        await screen.findByRole('heading', { level: 1, name: 'Atlas Cloud Services' });
        expect(screen.queryByRole('button', { name: 'New issue' })).not.toBeInTheDocument();
    });

    it('renders the non-leaky unavailable state when vendor detail is forbidden', async () => {
        mockGetVendor.mockRejectedValueOnce(
            new ApiClientError({
                status: 403,
                messageKey: 'errorKeys.forbidden',
            })
        );

        render(<VendorDetailPage />);

        await screen.findByRole('heading', { name: /record unavailable/i });
        expect(screen.queryByRole('heading', { name: /access denied/i })).not.toBeInTheDocument();
        expect(screen.queryByRole('heading', { level: 1, name: 'Atlas Cloud Services' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'New issue' })).not.toBeInTheDocument();
    });

    it('shows unarchive instead of archive for inactive vendors', async () => {
        mockGetVendor.mockResolvedValueOnce(vendorFixture({
            id: 31,
            name: 'Atlas Cloud Services',
            vendor_type: 'ict',
            legal_name: 'Atlas Cloud Services LLC',
            registration_id: 'REG-123',
            country: 'CZ',
            website: 'https://atlas.example.com',
            description: 'Cloud hosting partner for platform workloads.',
            department_name: 'IT',
            outsourcing_owner_name: 'Anna Kowalski',
            outsourcing_owner_user_id: 2,
            process: 'Infrastructure',
            subprocess: 'Hosting',
            risk_score_1_5: 3,
            supports_important_core_insurance_function: true,
            dora_relevant: true,
            is_significant_vendor: false,
            capabilities: {
                protected_change_requires_approval: true,
                can_archive: false,
                can_restore: true,
                can_create_issue: true,
            },
        }));

        render(<VendorDetailPage />);

        await screen.findByRole('heading', { level: 1, name: 'Atlas Cloud Services' });
        expect(screen.queryByRole('button', { name: 'Archive' })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Unarchive' })).toBeInTheDocument();
    });

    it('shows and cancels a pending protected Vendor proposal', async () => {
        const baseVendor = await mockGetVendor(31);
        mockGetVendor.mockClear();
        mockGetVendor.mockResolvedValue(vendorFixture({
            ...baseVendor,
            capabilities: {
                protected_change_requires_approval: true,
                can_archive: false,
                can_update: false,
                has_pending_change: true,
                business_edit_blocked: true,
            },
            pending_change: {
                approval_id: 87,
                proposal_id: 'proposal-87', proposal_version: 1, status: 'pending', generic_label: 'protected_vendor_change',
                mutation_kind: 'vendor.edit',
                reason: 'Material service change',
                requested_by_name: 'Alice Requester',
                requested_at: '2026-07-30T08:30:00Z',
                before: { name: 'Atlas Cloud Services' },
                after: { name: 'Atlas Critical Cloud' },
                derived_impact: {
                    before: { tier: 'standard' },
                    after: { tier: 'critical' },
                },
                impacted_resources: [],
                relationship_change: null,
                capabilities: {
                    can_view_diff: true,
                    can_cancel: true,
                },
            },
        }));

        render(<VendorDetailPage />);

        await screen.findByTestId('vendor-pending-change');
        fireEvent.click(within(screen.getByTestId('vendor-pending-change')).getByRole('button', { name: 'Cancel request' }));
        expect(mockCancelApproval).not.toHaveBeenCalled();
        const dialog = screen.getByRole('alertdialog');
        expect(dialog).toHaveTextContent('Atlas Cloud Services');
        fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel request' }));

        await waitFor(() => expect(mockCancelApproval).toHaveBeenCalledWith(87));
        expect(mockGetVendor).toHaveBeenCalledTimes(2);
    });

    it('submits an archive reason and keeps a queued Vendor archive on the vendor with the pending notice (D12)', async () => {
        mockArchiveVendor.mockResolvedValue({
            status: 'approval_required',
            approval_id: 87,
            proposal_id: '55',
            message: 'Queued for approval', action_type: 'archive', pending_fields: [],
            proposal_version: 1,
        });

        render(<VendorDetailPage />);

        await screen.findByRole('heading', { level: 1, name: 'Atlas Cloud Services' });
        fireEvent.click(screen.getAllByRole('button', { name: 'Archive' }).at(-1)!);
        fireEvent.change(screen.getByLabelText(/Request reason/), {
            target: { value: 'Contract termination' },
        });
        fireEvent.click(screen.getAllByRole('button', { name: 'Archive' }).at(-1)!);

        await waitFor(() => expect(mockArchiveVendor).toHaveBeenCalledWith(31, 'Contract termination'));
        expect(mockNavigate).toHaveBeenCalledWith(
            { pathname: '/vendors/31', search: '', hash: '' },
            { replace: true, state: { approvalQueued: { approvalId: 87 } } },
        );
    });

    it('keeps an exact rejected Vendor archive rationale in the open dialog', async () => {
        mockArchiveVendor.mockRejectedValueOnce(new Error('rejected'));
        render(<VendorDetailPage />);

        await screen.findByRole('heading', { level: 1, name: 'Atlas Cloud Services' });
        fireEvent.click(screen.getAllByRole('button', { name: 'Archive' }).at(-1)!);
        const dialog = screen.getByRole('alertdialog');
        const reason = within(dialog).getByRole('textbox', { name: /Request reason/ });
        fireEvent.change(reason, { target: { value: '  Exact Vendor rationale  ' } });
        fireEvent.click(within(dialog).getByRole('button', { name: 'Archive' }));

        expect(await within(dialog).findByRole('alert')).toHaveTextContent(
            'Failed to archive the vendor. Please try again.',
        );
        expect(reason).toHaveValue('  Exact Vendor rationale  ');
        expect(mockArchiveVendor).toHaveBeenCalledWith(31, '  Exact Vendor rationale  ');
    });

    it('shows the persistent pending-approval notice from router state and keeps the list return on Back', async () => {
        const returnTo = '/vendors?q=cloud&page=3#group-heading';
        mockLocation = {
            pathname: '/vendors/31',
            search: `?return_to=${encodeURIComponent(returnTo)}`,
            hash: '#linked-result',
            state: { approvalQueued: { approvalId: 87 } },
        };

        // The notice links to the request, so this case renders inside a router.
        render(<VendorDetailPage />);

        const notice = await screen.findByTestId('approval-queued-notice');
        expect(within(notice).getByRole('link')).toHaveAttribute('href', '/approvals?tab=mine&approvalId=87');
        const detailLocation = { pathname: mockLocation.pathname, search: mockLocation.search, hash: mockLocation.hash };
        fireEvent.click(within(notice).getByRole('button', { name: 'Dismiss message' }));
        expect(mockNavigate).toHaveBeenLastCalledWith(detailLocation, { replace: true, state: null });

        fireEvent.click(screen.getByRole('button', { name: /back to vendors/i }));
        expect(mockNavigate).toHaveBeenLastCalledWith(returnTo);
    });

    it('replace-normalizes only invalid legacy detail keys and preserves the working set', async () => {
        const returnTo = '/vendors?q=cloud&page=3#group-heading';
        const preservedSearch = new URLSearchParams({
            return_to: returnTo,
            source: 'review',
        });
        const legacySearch = new URLSearchParams(preservedSearch);
        legacySearch.set('tab', 'operations');
        legacySearch.set('section', 'sla');
        mockLocation = {
            pathname: '/vendors/31',
            search: `?${legacySearch.toString()}`,
            hash: '#vendor-summary',
            state: null,
        };

        render(<VendorDetailPage />);

        await screen.findByRole('heading', { level: 1, name: 'Atlas Cloud Services' });
        await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith({
            pathname: '/vendors/31',
            search: `?${preservedSearch.toString()}`,
            hash: '#vendor-summary',
        }, { replace: true }));
    });

    it('re-runs deep-link scrolling when only the vendor pathname changes', async () => {
        let scheduledFrame: FrameRequestCallback | null = null;
        const requestAnimationFrameSpy = vi
            .spyOn(window, 'requestAnimationFrame')
            .mockImplementation((callback: FrameRequestCallback) => {
                scheduledFrame = callback;
                return 1;
            });
        const cancelAnimationFrameSpy = vi
            .spyOn(window, 'cancelAnimationFrame')
            .mockImplementation(() => {});

        mockLocation = {
            pathname: '/vendors/31',
            search: '?tab=assessments&section=schedule',
            hash: '',
            state: null,
        };

        const { rerender } = render(<VendorDetailPage />);

        const target = await screen.findByTestId('vendor-linked-kris-target');
        const scrollIntoViewMock = vi.fn();
        Object.defineProperty(target, 'scrollIntoView', {
            configurable: true,
            value: scrollIntoViewMock,
        });

        await waitFor(() => expect(scheduledFrame).not.toBeNull());
        await act(() => {
            scheduledFrame?.(0);
            return Promise.resolve();
        });
        expect(scrollIntoViewMock).toHaveBeenCalledTimes(1);

        mockLocation = {
            pathname: '/vendors/32',
            search: '?tab=assessments&section=schedule',
            hash: '',
            state: null,
        };

        rerender(<VendorDetailPage />);

        await waitFor(() => expect(scheduledFrame).not.toBeNull());
        await act(() => {
            scheduledFrame?.(0);
            return Promise.resolve();
        });
        expect(scrollIntoViewMock).toHaveBeenCalledTimes(2);

        requestAnimationFrameSpy.mockRestore();
        cancelAnimationFrameSpy.mockRestore();
    });

    it('reconciles a saved Vendor edit directly into the shared detail cache before switching back to view mode', async () => {
        mockLocation = { pathname: '/vendors/31/edit', search: '', hash: '', state: null };
        mockGetVendor.mockResolvedValueOnce(vendorFixture({
            id: 31,
            name: 'Atlas Cloud Services',
            capabilities: {
                can_read: true,
                can_update: true,
                can_archive: true,
                can_restore: false,
                business_edit_blocked: false,
            },
        }));

        const { rerender } = render(<VendorDetailPage mode="edit" />);
        fireEvent.click(await screen.findByRole('button', { name: 'Save vendor edit' }));
        expect(mockNavigate).toHaveBeenCalledWith('/vendors/31?return_to=%2Fvendors');

        mockLocation = { pathname: '/vendors/31', search: '', hash: '', state: null };
        rerender(<VendorDetailPage mode="view" />);
        expect(await screen.findByRole('heading', { level: 1, name: 'Atlas Cloud Updated' })).toBeInTheDocument();
        expect(mockGetVendor).toHaveBeenCalledTimes(1);
    });
});
