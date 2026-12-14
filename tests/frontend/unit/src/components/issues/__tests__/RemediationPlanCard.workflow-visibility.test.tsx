import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { RouterProvider, createMemoryRouter } from 'react-router-dom';
import { RemediationPlanCard } from '@/components/issues/RemediationPlanCard';
import type { Issue, IssueCapabilities } from '@/types/issue';
import { createTestQueryClient } from '@test/queryClient';

const mockListAssignableOwners = vi.hoisted(() => vi.fn());

vi.mock('@/services/issuesApi', () => ({
    issuesApi: {
        listAssignableOwners: mockListAssignableOwners,
        get: vi.fn(),
        assign: vi.fn(),
        startRemediation: vi.fn(),
        updateProgress: vi.fn(),
        requestException: vi.fn(),
        approveException: vi.fn(),
        close: vi.fn(),
    },
}));

function makeIssue(overrides: Partial<Issue> = {}): Issue {
    return {
        id: 11,
        title: 'Issue title',
        severity: 'high',
        status: 'open',
        source_type: 'manual',
        source_id: null,
        department_id: 5,
        department_name: 'Risk Management',
        owner_user_id: 2,
        owner_user_name: 'Anna Kowalski',
        opened_at: '2026-02-01T10:00:00Z',
        due_at: '2026-02-20T10:00:00Z',
        closed_at: null,
        created_at: '2026-02-01T10:00:00Z',
        updated_at: '2026-02-01T10:00:00Z',
        risk_contexts: [],
        vendor_contexts: [],
        description: 'Desc',
        created_by_id: 2,
        created_by_name: 'Anna Kowalski',
        validation_note: null,
        links: [],
        remediation_plan: {
            id: 1,
            issue_id: 11,
            status: 'active',
            progress_percent: 50,
            owner_user_id: 2,
            owner_user_name: 'Anna Kowalski',
            target_date: '2026-02-20T10:00:00Z',
            blocker_reason: null,
            completion_notes: null,
            completed_at: null,
            created_at: '2026-02-01T10:00:00Z',
            updated_at: '2026-02-01T10:00:00Z',
        },
        exceptions: [],
        capabilities: {
            can_read: true,
            can_update: true,
            can_change_department: true,
            can_assign_owner: true,
            can_clear_owner: true,
            can_start_remediation: true,
            can_update_remediation_progress: true,
            can_mark_remediation_blocked: true,
            can_mark_remediation_completed: true,
            can_request_exception: true,
            can_approve_exception: true,
            can_revoke_exception: true,
            can_close: true,
            can_link_risk: true,
            can_link_control: true,
            can_link_execution: true,
            can_link_kri: true,
            can_link_vendor: true,
            can_unlink_entities: true,
            can_view_risk_contexts: true,
            can_view_vendor_contexts: true,
            can_use_department_lookup: true,
            can_use_owner_lookup: true,
            is_owner: true,
            is_closed: false,
            has_active_exception: false,
            has_pending_exception_request: false,
        },
        ...overrides,
    };
}

function capabilitiesWith(overrides: Partial<IssueCapabilities>): IssueCapabilities {
    const capabilities = makeIssue().capabilities;
    if (!capabilities) throw new Error('the issue fixture must carry capabilities');
    return { ...capabilities, ...overrides };
}

describe('RemediationPlanCard workflow visibility', () => {
    beforeEach(() => {
        vi.clearAllMocks();
    });

    function renderCard(issue: Issue) {
        const queryClient = createTestQueryClient();
        const router = createMemoryRouter([
            { path: '/', element: <RemediationPlanCard issue={issue} /> },
        ]);

        return render(
            <QueryClientProvider client={queryClient}>
                <RouterProvider router={router} />
            </QueryClientProvider>
        );
    }

    it('hides mutation actions when issue is closed and keeps summary visible', () => {
        mockListAssignableOwners.mockResolvedValue([{ id: 2, name: 'Anna Kowalski', role_name: 'CRO', department_name: 'Risk Management' }]);

        renderCard(makeIssue({ status: 'closed', closed_at: '2026-02-05T10:00:00Z' }));

        expect(screen.getByText(/This issue is closed\./i)).toBeInTheDocument();
        expect(screen.getByTestId('workflow-summary-card')).toBeInTheDocument();
        expect(screen.getByTestId('workflow-closed-card')).toBeInTheDocument();
        expect(mockListAssignableOwners).not.toHaveBeenCalled();

        expect(screen.queryByRole('button', { name: 'Assign' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Start Remediation' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Update Progress' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Request Exception' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Approve Exception' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Close Issue' })).not.toBeInTheDocument();
    });

    it('shows workflow actions for non-closed issue and hides approve exception when no request exists', async () => {
        mockListAssignableOwners.mockResolvedValue([{ id: 2, name: 'Anna Kowalski', role_name: 'CRO', department_name: 'Risk Management' }]);

        renderCard(makeIssue({ status: 'open', exceptions: [] }));

        await waitFor(() => expect(mockListAssignableOwners).toHaveBeenCalled());

        expect(screen.getByTestId('workflow-assignment-card')).toBeInTheDocument();
        expect(screen.getByTestId('workflow-progress-card')).toBeInTheDocument();
        expect(screen.getByTestId('workflow-exception-card')).toBeInTheDocument();
        expect(screen.getByTestId('workflow-closure-card')).toBeInTheDocument();

        expect(screen.getByRole('button', { name: 'Assign' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Start Remediation' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Update Progress' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Request Exception' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Close Issue' })).toBeInTheDocument();

        expect(screen.queryByRole('button', { name: 'Approve Exception' })).not.toBeInTheDocument();
    });

    it('shows approve exception action only when a requested exception exists', async () => {
        mockListAssignableOwners.mockResolvedValue([{ id: 2, name: 'Anna Kowalski', role_name: 'CRO', department_name: 'Risk Management' }]);

        renderCard(makeIssue({
            status: 'in_progress',
            exceptions: [
                {
                    id: 9,
                    issue_id: 11,
                    status: 'requested',
                    reason: 'Need temporary exception',
                    requested_by_id: 2,
                    requested_by_name: 'Anna Kowalski',
                    approved_by_id: null,
                    approved_by_name: null,
                    requested_at: '2026-02-02T10:00:00Z',
                    approved_at: null,
                    expires_at: null,
                    created_at: '2026-02-02T10:00:00Z',
                    updated_at: '2026-02-02T10:00:00Z',
                },
            ],
        }));

        await waitFor(() => expect(mockListAssignableOwners).toHaveBeenCalled());

        expect(screen.getByRole('button', { name: 'Approve Exception' })).toBeInTheDocument();
    });

    it.each([
        ['can_assign_owner', ['Assign', 'Start Remediation']],
        ['can_start_remediation', ['Start Remediation']],
        ['can_update_remediation_progress', ['Update Progress']],
        ['can_request_exception', ['Request Exception']],
        ['can_approve_exception', ['Approve Exception']],
        ['can_close', ['Close Issue']],
    ] as const)('hides only the actions gated by a false %s backend capability', async (capability, hidden) => {
        // #255: the card renders the workflow's capability projection; local role or
        // status heuristics must not re-enable an action the backend denied.
        mockListAssignableOwners.mockResolvedValue([{ id: 2, name: 'Anna Kowalski', role_name: 'CRO', department_name: 'Risk Management' }]);
        const requested = {
            id: 9,
            issue_id: 11,
            status: 'requested' as const,
            reason: 'Need temporary exception',
            requested_by_id: 2,
            requested_by_name: 'Anna Kowalski',
            approved_by_id: null,
            approved_by_name: null,
            requested_at: '2026-02-02T10:00:00Z',
            approved_at: null,
            expires_at: null,
            created_at: '2026-02-02T10:00:00Z',
            updated_at: '2026-02-02T10:00:00Z',
        };
        renderCard(makeIssue({
            exceptions: [requested],
            capabilities: capabilitiesWith({ [capability]: false }),
        }));

        await waitFor(() => expect(mockListAssignableOwners).toHaveBeenCalled());

        const all = ['Assign', 'Start Remediation', 'Update Progress', 'Request Exception', 'Approve Exception', 'Close Issue'];
        for (const name of all) {
            const action = screen.queryByRole('button', { name });
            if ((hidden as readonly string[]).includes(name)) expect(action, name).not.toBeInTheDocument();
            else expect(action, name).toBeInTheDocument();
        }
    });

    it('does not load assignable owners when the owner lookup capability is false', async () => {
        renderCard(makeIssue({ capabilities: capabilitiesWith({ can_use_owner_lookup: false }) }));

        expect(await screen.findByRole('button', { name: 'Assign' })).toBeInTheDocument();
        expect(mockListAssignableOwners).not.toHaveBeenCalled();
    });
});
