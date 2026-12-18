import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { HttpResponse, http } from 'msw';
import { Link, RouterProvider, createMemoryRouter, useLocation, useNavigate } from 'react-router-dom';
import { beforeEach, describe, expect, it } from 'vitest';

import { ApprovalQueuedNotice } from '@/components/approvals/ApprovalQueuedNotice';
import { ControlForm } from '@/components/control-form/ControlFormContainer';
import { FeedbackProvider } from '@/contexts/FeedbackContext';
import i18n from '@/i18n';
import type { Control } from '@/types/control';
import { renderWithoutProviders as render } from '@test/render';
import { server } from '@test/mocks/server';

const initialControl: Control = {
    id: 31,
    name: 'Baseline control',
    description: 'Baseline control description',
    control_form: 'manual',
    data_source: 'Claims ledger',
    methodology_reference: 'CTRL-31',
    process_owner_position: 'Claims manager',
    control_owner_id: 99,
    department_id: 1,
    frequency: 'monthly',
    risk_level: 3,
    status: 'active',
    is_archived: false,
    created_at: '2026-08-01T10:00:00Z',
    updated_at: '2026-08-01T10:00:00Z',
};

function ControlEditHarness({ control = initialControl, isEdit = true }: { control?: Control; isEdit?: boolean }) {
    const navigate = useNavigate();
    return (
        <>
            <Link to="/done">Leave route</Link>
            <ControlForm
                initialData={control}
                isEdit={isEdit}
                onCancel={() => navigate('/done')}
                onSuccess={() => navigate('/done')}
            />
        </>
    );
}

function Destination() {
    return <p>Destination reached</p>;
}

function ControlDetailDestination() {
    const location = useLocation();
    return (
        <>
            <ApprovalQueuedNotice />
            <p>Control detail {location.pathname}</p>
        </>
    );
}

function renderControlEdit(control?: Control, isEdit = true) {
    const router = createMemoryRouter([
        { path: '/edit', element: <ControlEditHarness control={control} isEdit={isEdit} /> },
        { path: '/done', element: <Destination /> },
        { path: '/controls/31', element: <ControlDetailDestination /> },
    ], { initialEntries: ['/edit'] });
    render(<FeedbackProvider><RouterProvider router={router} /></FeedbackProvider>);
    return router;
}

function moveToStep(name: string) {
    fireEvent.click(screen.getByRole('button', { name }));
}

function submitChangedControl() {
    fireEvent.change(screen.getByDisplayValue('Baseline control'), {
        target: { value: 'Changed control' },
    });
    moveToStep('Link risk');
    fireEvent.click(screen.getByRole('button', { name: 'Edit control' }));
    return Promise.resolve();
}

describe('ControlForm dirty-task protection', () => {
    beforeEach(() => {
        server.use(
            http.get('*/api/v1/departments', () => HttpResponse.json([])),
        );
    });

    it('prompts before leaving after a writable field changes', async () => {
        const router = renderControlEdit();
        await screen.findByTestId('control-form-lookups-ready');

        fireEvent.change(screen.getByDisplayValue('Baseline control'), {
            target: { value: 'Changed control' },
        });
        fireEvent.click(screen.getByRole('link', { name: 'Leave route' }));
        expect(await screen.findByRole('alertdialog')).toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: 'Stay' }));
        expect(router.state.location.pathname).toBe('/edit');
    });

    it('does not treat owner lookup text as form data', async () => {
        const withoutOwner = { ...initialControl, control_owner_id: undefined };
        renderControlEdit(withoutOwner);
        await screen.findByTestId('control-form-lookups-ready');
        moveToStep('Ownership');
        fireEvent.change(screen.getByPlaceholderText('Search owners...'), {
            target: { value: 'lookup only' },
        });
        moveToStep('Identity');
        fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
        expect(await screen.findByText('Destination reached')).toBeInTheDocument();
        expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    });

    it('includes the optional Risk link draft in the dirty snapshot', async () => {
        const router = renderControlEdit();
        await screen.findByTestId('control-form-lookups-ready');

        moveToStep('Link risk');
        fireEvent.click(screen.getByRole('button', { name: /Authentication Drift/i }));
        moveToStep('Identity');
        fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));

        expect(await screen.findByRole('alertdialog')).toBeInTheDocument();
        expect(router.state.location.pathname).toBe('/edit');
    });

    it('treats removing a selected Risk as an exact undo of its link metadata', async () => {
        const user = userEvent.setup({ delay: null });
        renderControlEdit();
        await screen.findByTestId('control-form-lookups-ready');

        moveToStep('Link risk');
        fireEvent.click(screen.getByRole('button', { name: /Authentication Drift/i }));
        await user.click(screen.getByRole('combobox'));
        await user.click(await screen.findByRole('option', { name: 'Low' }));
        fireEvent.change(screen.getByPlaceholderText('Rationale for this link...'), {
            target: { value: 'Temporary link notes' },
        });
        const selectedRiskCard = screen.getByText('Authentication Drift').closest('.p-4');
        expect(selectedRiskCard).not.toBeNull();
        fireEvent.click(within(selectedRiskCard as HTMLElement).getByRole('button'));
        moveToStep('Identity');
        fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));

        expect(await screen.findByText('Destination reached')).toBeInTheDocument();
        expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    });

    it('keeps a changed create draft dirty and becomes clean after an exact revert', async () => {
        const router = renderControlEdit(initialControl, false);
        await screen.findByTestId('control-form-lookups-ready');

        fireEvent.change(screen.getByDisplayValue('Baseline control'), {
            target: { value: 'Changed create control' },
        });
        fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
        expect(await screen.findByRole('alertdialog')).toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: 'Stay' }));
        expect(router.state.location.pathname).toBe('/edit');

        fireEvent.change(screen.getByDisplayValue('Changed create control'), {
            target: { value: 'Baseline control' },
        });
        fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));

        expect(await screen.findByText('Destination reached')).toBeInTheDocument();
        expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    });

    it('accepts a direct save before success navigation', async () => {
        server.use(
            http.patch('*/api/v1/controls/31', async ({ request }) => {
                const body = await request.json() as Record<string, unknown>;
                return HttpResponse.json({ ...initialControl, ...body });
            }),
        );

        renderControlEdit();
        await screen.findByTestId('control-form-lookups-ready');
        await submitChangedControl();
        expect(await screen.findByText('Destination reached')).toBeInTheDocument();
        expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    });

    it('accepts a direct create before success navigation', async () => {
        server.use(
            http.post('*/api/v1/controls', async ({ request }) => {
                const body = await request.json() as Record<string, unknown>;
                return HttpResponse.json({ ...initialControl, ...body, id: 72 }, { status: 201 });
            }),
        );
        renderControlEdit(initialControl, false);
        await screen.findByTestId('control-form-lookups-ready');
        fireEvent.change(screen.getByDisplayValue('Baseline control'), {
            target: { value: 'Changed control' },
        });
        for (let step = 0; step < 4; step += 1) {
            fireEvent.click(screen.getByRole('button', { name: 'Next' }));
        }
        fireEvent.click(screen.getByRole('button', { name: 'Create control' }));

        expect(await screen.findByText('Destination reached')).toBeInTheDocument();
        expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    });

    it('locks submitted Control fields until a deferred save settles', async () => {
        const user = userEvent.setup({ delay: null });
        let resolveSave: ((response: Response) => void) | undefined;
        server.use(
            http.patch('*/api/v1/controls/31', () => new Promise<Response>((resolve) => {
                resolveSave = resolve;
            })),
        );
        renderControlEdit();
        await screen.findByTestId('control-form-lookups-ready');
        fireEvent.change(screen.getByDisplayValue('Baseline control'), {
            target: { value: 'Changed control' },
        });
        moveToStep('Link risk');
        fireEvent.click(screen.getByRole('button', { name: /Authentication Drift/i }));
        const notes = screen.getByPlaceholderText('Rationale for this link...');
        fireEvent.change(notes, { target: { value: 'Submitted link notes' } });
        fireEvent.click(screen.getByRole('button', { name: 'Edit control' }));

        await waitFor(() => expect(notes).toBeDisabled());
        await user.type(notes, 'Late mutation');
        expect(notes).toHaveValue('Submitted link notes');

        await act(() => {
            resolveSave?.(HttpResponse.json({ ...initialControl, name: 'Changed control' }));
            return Promise.resolve();
        });
        expect(await screen.findByText('Destination reached')).toBeInTheDocument();
    });

    it('accepts the saved entity and raises a warning toast when Risk linking fails (D9)', async () => {
        server.use(
            http.patch('*/api/v1/controls/31', async ({ request }) => {
                const body = await request.json() as Record<string, unknown>;
                return HttpResponse.json({ ...initialControl, ...body });
            }),
            http.post('*/api/v1/controls/31/risks', () =>
                HttpResponse.json({ detail: 'Risk link failed' }, { status: 500 })),
        );

        renderControlEdit();
        await screen.findByTestId('control-form-lookups-ready');
        fireEvent.change(screen.getByDisplayValue('Baseline control'), {
            target: { value: 'Changed control' },
        });
        moveToStep('Link risk');
        fireEvent.click(screen.getByRole('button', { name: /Authentication Drift/i }));
        fireEvent.click(screen.getByRole('button', { name: 'Edit control' }));

        expect(await screen.findByText('Destination reached')).toBeInTheDocument();
        const toast = screen.getByText('Control updated, but linking the selected risk failed.').closest('li');
        expect(toast).toHaveAttribute('data-tone', 'warning');
        expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    });

    it('uses the create-mode warning when Risk linking fails after creation', async () => {
        server.use(
            http.post('*/api/v1/controls', async ({ request }) => {
                const body = await request.json() as Record<string, unknown>;
                return HttpResponse.json({ ...initialControl, ...body, id: 72 }, { status: 201 });
            }),
            http.post('*/api/v1/controls/72/risks', () =>
                HttpResponse.json({ detail: 'Risk link failed' }, { status: 500 })),
        );
        renderControlEdit(initialControl, false);
        await screen.findByTestId('control-form-lookups-ready');
        fireEvent.change(screen.getByDisplayValue('Baseline control'), {
            target: { value: 'Changed control' },
        });
        for (let step = 0; step < 4; step += 1) {
            fireEvent.click(screen.getByRole('button', { name: 'Next' }));
        }
        fireEvent.click(screen.getByRole('button', { name: /Authentication Drift/i }));
        fireEvent.click(screen.getByRole('button', { name: 'Create control' }));

        expect(await screen.findByText('Destination reached')).toBeInTheDocument();
        const toast = screen.getByText('Control created, but linking the selected risk failed.').closest('li');
        expect(toast).toHaveAttribute('data-tone', 'warning');
        expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    });

    it('provides localized create and update Risk-link failure warnings', async () => {
        await i18n.loadLanguages(['en', 'cs']);
        expect(i18n.t('controls:form.risk_link_failed_after_create', { lng: 'en' }))
            .toBe('Control created, but linking the selected risk failed.');
        expect(i18n.t('controls:form.risk_link_failed_after_update', { lng: 'en' }))
            .toBe('Control updated, but linking the selected risk failed.');
        expect(i18n.t('controls:form.risk_link_failed_after_create', { lng: 'cs' }))
            .toBe('Kontrola byla vytvořena, ale propojení s vybraným rizikem se nezdařilo.');
        expect(i18n.t('controls:form.risk_link_failed_after_update', { lng: 'cs' }))
            .toBe('Kontrola byla aktualizována, ale propojení s vybraným rizikem se nezdařilo.');
    });

    it('accepts a queued save and returns to the control with the pending notice (D12 / PM-2)', async () => {
        server.use(
            http.patch('*/api/v1/controls/31', () => HttpResponse.json({
                status: 'approval_required',
                approval_id: 91,
                action_type: 'edit',
                message: 'Control update queued for approval.',
                pending_fields: ['name'],
            }, { status: 202 })),
        );
        renderControlEdit();
        await screen.findByTestId('control-form-lookups-ready');
        await submitChangedControl();
        // The dirty guard accepted the queued snapshot, so the return is not blocked.
        expect(await screen.findByText('Control detail /controls/31')).toBeInTheDocument();
        const notice = screen.getByTestId('approval-queued-notice');
        expect(within(notice).getByRole('link')).toHaveAttribute('href', '/approvals?tab=mine&approvalId=91');
        expect((await screen.findByText('Submitted for approval')).closest('li')).toHaveAttribute('data-tone', 'success');
        expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    });

    it('keeps a failed save dirty', async () => {
        server.use(
            http.patch('*/api/v1/controls/31', () =>
                HttpResponse.json({ detail: 'Control save failed' }, { status: 500 })),
        );
        renderControlEdit();
        await screen.findByTestId('control-form-lookups-ready');
        await submitChangedControl();
        expect(await screen.findByText(/Server error/i)).toBeInTheDocument();
        fireEvent.click(screen.getByRole('link', { name: 'Leave route' }));
        expect(await screen.findByRole('alertdialog')).toBeInTheDocument();
    });

    it('shows a failed step check on its field and moves focus there (AX-04)', async () => {
        renderControlEdit({ ...initialControl, description: '' });
        await screen.findByTestId('control-form-lookups-ready');
        fireEvent.click(screen.getByRole('button', { name: 'Next' }));
        const description = await screen.findByRole('textbox', { name: /Description/ });
        expect(description).toHaveAttribute('aria-invalid', 'true');
        expect(description).toHaveAccessibleDescription('Description is required.');
        await waitFor(() => expect(description).toHaveFocus());
    });
});
