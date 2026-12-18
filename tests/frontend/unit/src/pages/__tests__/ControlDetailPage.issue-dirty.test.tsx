import { controlFixture } from './pageFixtures';
import type * as MockcontrolApiModule from '@/services/controlApi';
import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClientProvider } from '@tanstack/react-query';
import {
    Link,
    Outlet,
    RouterProvider,
    createMemoryRouter,
} from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ControlDetailPage } from '@/pages/ControlDetailPage';
import { createTestQueryClient } from '@test/queryClient';
import { renderWithoutProviders as render } from '@test/render';

const getControlMock = vi.fn<typeof MockcontrolApiModule.controlApi.getControl>();
const getExecutionsMock = vi.fn<typeof MockcontrolApiModule.controlApi.getExecutions>();
const getLinkedRisksMock = vi.fn<typeof MockcontrolApiModule.controlApi.getLinkedRisks>();

vi.mock('@/services/controlApi', () => ({
    controlApi: {
        deleteControl: vi.fn(),
        getControl: (...args: Parameters<typeof getControlMock>) => getControlMock(...args),
        getExecutions: (...args: Parameters<typeof getExecutionsMock>) => getExecutionsMock(...args),
        getLinkedRisks: (...args: Parameters<typeof getLinkedRisksMock>) => getLinkedRisksMock(...args),
        linkRisk: vi.fn(),
        restoreControl: vi.fn(),
        unlinkRisk: vi.fn(),
    },
}));

vi.mock('@/services/issuesApi', () => ({
    issuesApi: {
        createContextual: vi.fn(),
    },
}));

vi.mock('@/services/riskApi', () => ({
    riskApi: { getRisk: vi.fn() },
}));

// The real ExecutionLogModal is not mocked: its own dirty-task guard must not
// register a second route blocker beside the issue guard while it is closed (PG-22).

function TestShell() {
    return (
        <>
            <nav aria-label="Sidebar">
                <Link to="/controls">Sidebar Controls</Link>
            </nav>
            <Outlet />
        </>
    );
}

function renderControlHistory() {
    const router = createMemoryRouter([
        {
            path: '/',
            element: <TestShell />,
            children: [
                { path: 'before-control', element: <p>Previous page</p> },
                { path: 'controls', element: <p>Controls destination</p> },
                { path: 'controls/:id', element: <ControlDetailPage /> },
            ],
        },
    ], {
        initialEntries: ['/before-control', '/controls/13?tab=history'],
        initialIndex: 1,
    });

    render(
        <QueryClientProvider client={createTestQueryClient()}>
            <RouterProvider router={router} />
        </QueryClientProvider>,
    );
    return router;
}

async function expectStayForSidebarAndBack(
    router: ReturnType<typeof renderControlHistory>,
    expectedTitle: string,
) {
    const user = userEvent.setup({ delay: null });
    await user.click(screen.getByRole('link', { name: 'Sidebar Controls' }));
    expect(await screen.findByRole('alertdialog')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Stay' }));
    expect(router.state.location.pathname).toBe('/controls/13');
    expect(router.state.location.search).toBe('?tab=history');
    expect(screen.getByPlaceholderText('Issue title')).toHaveValue(expectedTitle);

    await act(async () => {
        await router.navigate(-1);
    });
    expect(await screen.findByRole('alertdialog')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Stay' }));
    expect(router.state.location.pathname).toBe('/controls/13');
    expect(router.state.location.search).toBe('?tab=history');
    expect(screen.getByPlaceholderText('Issue title')).toHaveValue(expectedTitle);
}

describe('ControlDetailPage contextual issue dirty guards', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        getControlMock.mockResolvedValue(controlFixture({
            id: 13,
            name: 'Quarterly Access Review',
            description: 'Ensure privileged access is reviewed.',
            status: 'active',
            risk_level: 3,
            frequency: 'monthly',
            control_form: 'manual',
            control_owner_id: 2,
            monitoring_status: 'passed',
            capabilities: {
                can_create_issue: true,
                can_log_execution: true,
            },
        }));
        getLinkedRisksMock.mockResolvedValue([]);
        getExecutionsMock.mockResolvedValue([{
            id: 81,
            control_id: 13,
            result: 'failed',
            findings: 'Privileged access evidence is incomplete.',
            executed_at: '2026-08-28T08:00:00Z',
            executed_by_id: 2,
            executed_by: { id: 2, name: 'Anna Kowalski' },
            created_at: '2026-08-28T08:00:00Z',
        }]);
    });

    it('keeps the header quick-create draft on sidebar and browser Back without a blocker collision', async () => {
        const user = userEvent.setup({ delay: null });
        const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {});
        const router = renderControlHistory();

        await waitFor(() => expect(screen.getAllByRole('button', { name: 'New issue' })).toHaveLength(2));
        await user.click(screen.getAllByRole('button', { name: 'New issue' })[0]);

        expect(screen.getAllByRole('dialog')).toHaveLength(1);
        expect(screen.getAllByPlaceholderText('Issue title')).toHaveLength(1);
        const title = screen.getByPlaceholderText('Issue title');
        await user.clear(title);
        await user.type(title, 'Header access evidence follow-up');

        await expectStayForSidebarAndBack(router, 'Header access evidence follow-up');
        expect(warnSpy.mock.calls.flat().join(' ')).not.toContain('A router only supports one blocker at a time');
    });

    it('keeps the execution quick-create draft on sidebar and browser Back without a blocker collision', async () => {
        const user = userEvent.setup({ delay: null });
        const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {});
        const router = renderControlHistory();

        await waitFor(() => expect(screen.getAllByRole('button', { name: 'New issue' })).toHaveLength(2));
        const executionCard = screen.getByText('Failed').closest('[data-slot="card"]');
        expect(executionCard).not.toBeNull();
        await user.click(within(executionCard as HTMLElement).getByRole('button', { name: 'New issue' }));

        expect(screen.getAllByRole('dialog')).toHaveLength(1);
        expect(screen.getAllByPlaceholderText('Issue title')).toHaveLength(1);
        const title = screen.getByPlaceholderText('Issue title');
        await user.clear(title);
        await user.type(title, 'Execution evidence follow-up');

        await expectStayForSidebarAndBack(router, 'Execution evidence follow-up');
        expect(warnSpy.mock.calls.flat().join(' ')).not.toContain('A router only supports one blocker at a time');
    });
});
