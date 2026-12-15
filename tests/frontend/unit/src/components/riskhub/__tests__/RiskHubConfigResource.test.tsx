import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { applyBootstrappedSession } from '@/services/session';
import { mockAuthUser } from '@test/mocks/handlers';
import { describe, expect, it, vi } from 'vitest';

import { useRiskHubConfigResource } from '@/components/riskhub/useRiskHubConfigResource';
import { riskHubCapabilityEnabled } from '@/components/riskhub/useRiskHubCapabilities';

vi.mock('@/services/apiClient', () => ({
    apiClient: {
        toUiMessageKey: () => 'errors.failed',
    },
}));

const feedback = vi.hoisted(() => ({
    error: vi.fn(),
    info: vi.fn(),
    success: vi.fn(),
    warning: vi.fn(),
}));

vi.mock('@/hooks/useFeedback', () => ({
    useFeedback: () => feedback,
}));

type TestItem = {
    id: number;
    name: string;
};

function renderResourceHarness(
    deleteResource: (id: number) => Promise<void>,
    restoreResource: (id: number) => Promise<void> = () => Promise.resolve(undefined),
) {
    applyBootstrappedSession({ token: 'config-session', user: mockAuthUser });
    const queryClient = new QueryClient({
        defaultOptions: {
            queries: { retry: false },
            mutations: { retry: false },
        },
    });

    function Harness() {
        const resource = useRiskHubConfigResource<TestItem, TestItem, TestItem>({
            queryKey: ['testResource'],
            load: () => Promise.resolve([{ id: 7, name: 'Retained item' }]),
            create: (item) => Promise.resolve(item),
            update: (_id, item) => Promise.resolve(item),
            delete: (id) => deleteResource(Number(id)),
            restore: (id) => restoreResource(Number(id)),
            itemId: (item) => item.id,
            itemName: (item) => item.name,
        });
        const item = resource.items[0];

        return (
            <div>
                <div data-testid="confirm-name">{resource.deleteConfirm?.name ?? ''}</div>
                <div data-testid="action-error">{resource.actionErrorKey ?? ''}</div>
                {item ? (
                    <button type="button" onClick={() => resource.requestDelete(item)}>
                        Request delete
                    </button>
                ) : null}
                <button type="button" onClick={() => void resource.handleDelete()}>
                    Confirm delete
                </button>
                <button type="button" onClick={() => void resource.handleSave({ id: 8, name: 'Saved item' })}>
                    Save
                </button>
                {item ? (
                    <button type="button" onClick={() => resource.handleRestore(item)}>
                        Restore
                    </button>
                ) : null}
            </div>
        );
    }

    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}><MemoryRouter initialEntries={['/riskhub']}>{children}</MemoryRouter></QueryClientProvider>
    );

    return render(<Harness />, { wrapper });
}

describe('useRiskHubConfigResource', () => {
    it('reads each Risk Hub action from its own capability and denies missing metadata', () => {
        const capabilities = { can_create: false, can_delete: true, can_restore: false, can_update: true };
        expect(riskHubCapabilityEnabled(capabilities, 'can_create')).toBe(false);
        expect(riskHubCapabilityEnabled(capabilities, 'can_delete')).toBe(true);
        expect(riskHubCapabilityEnabled(capabilities, 'can_restore')).toBe(false);
        expect(riskHubCapabilityEnabled(capabilities, 'can_update')).toBe(true);
        expect(riskHubCapabilityEnabled<typeof capabilities>(undefined, 'can_create')).toBe(false);
    });

    it('keeps delete confirmation open and sets the UI error key when delete fails', async () => {
        feedback.success.mockClear();
        const deleteResource = vi.fn().mockRejectedValue(new Error('delete failed'));
        renderResourceHarness(deleteResource);

        await screen.findByRole('button', { name: 'Request delete' });
        fireEvent.click(screen.getByRole('button', { name: 'Request delete' }));
        fireEvent.click(screen.getByRole('button', { name: 'Confirm delete' }));

        await waitFor(() => {
            expect(screen.getByTestId('action-error')).toHaveTextContent('errors.failed');
        });
        expect(screen.getByTestId('confirm-name')).toHaveTextContent('Retained item');
        expect(deleteResource).toHaveBeenCalledWith(7);
        expect(feedback.success).not.toHaveBeenCalled();
    });

    it('closes the confirmation and toasts a successful archive with the record name (D9)', async () => {
        feedback.success.mockClear();
        const deleteResource = vi.fn().mockResolvedValue(undefined);
        renderResourceHarness(deleteResource);

        fireEvent.click(await screen.findByRole('button', { name: 'Request delete' }));
        fireEvent.click(screen.getByRole('button', { name: 'Confirm delete' }));

        await waitFor(() => expect(feedback.success).toHaveBeenCalledWith({ title: 'Archived: Retained item' }));
        expect(screen.getByTestId('confirm-name')).toHaveTextContent('');
        expect(screen.getByTestId('action-error')).toHaveTextContent('');
    });

    it('toasts a successful save (D9)', async () => {
        feedback.success.mockClear();
        renderResourceHarness(vi.fn());

        fireEvent.click(await screen.findByRole('button', { name: 'Save' }));

        await waitFor(() => expect(feedback.success).toHaveBeenCalledWith({ title: 'Changes saved successfully.' }));
    });

    it('reports a failed row restore as an error toast without an unhandled rejection', async () => {
        feedback.error.mockClear();
        feedback.success.mockClear();
        const restoreResource = vi.fn().mockRejectedValue(new Error('restore failed'));
        renderResourceHarness(vi.fn(), restoreResource);

        fireEvent.click(await screen.findByRole('button', { name: 'Restore' }));

        await waitFor(() => {
            expect(feedback.error).toHaveBeenCalledWith(expect.objectContaining({ messageKey: 'errors.failed' }));
        });
        expect(restoreResource).toHaveBeenCalledWith(7);
        expect(feedback.success).not.toHaveBeenCalled();
        expect(screen.getByTestId('action-error')).toHaveTextContent('');
    });

    it('confirms a successful row restore with a success toast', async () => {
        feedback.error.mockClear();
        feedback.success.mockClear();
        const restoreResource = vi.fn().mockResolvedValue(undefined);
        renderResourceHarness(vi.fn(), restoreResource);

        fireEvent.click(await screen.findByRole('button', { name: 'Restore' }));

        await waitFor(() => expect(feedback.success).toHaveBeenCalledTimes(1));
        expect(restoreResource).toHaveBeenCalledWith(7);
        expect(feedback.error).not.toHaveBeenCalled();
    });
});
