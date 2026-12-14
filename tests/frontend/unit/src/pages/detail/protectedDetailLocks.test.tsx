const { confirmations, restoreRecords } = vi.hoisted(() => ({
    confirmations: new Map<string, (reason?: string) => unknown>(),
    restoreRecords: new Map<number, () => Promise<void>>(),
}));
import { QueryClientProvider } from '@tanstack/react-query';
import type { ReactElement } from 'react';
import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import { createMemoryRouter, RouterProvider, useParams } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { useProtectedDetailShell } from '@/pages/detail/useProtectedDetailShell';
import { useProtectedDetailState } from '@/pages/detail/useProtectedDetailState';
import { applyBootstrappedSession } from '@/services/session';
import { mockAuthUser } from '@test/mocks/handlers';
import { createTestQueryClient } from '@test/queryClient';
import { renderWithoutProviders as render } from '@test/render';

// Every rendered confirmation handler, keyed by its target, so a test can call
// the handler a stale render of record A produced after the route moved to B.
vi.mock('@/components/ConfirmDialog', () => ({
    ConfirmDialog: ({ isOpen, message, onConfirm }: {
        isOpen: boolean;
        message?: string;
        onConfirm: (reason?: string) => unknown;
    }) => {
        if (!isOpen) return null;
        confirmations.set(message ?? '', onConfirm);
        return <button type="button" onClick={() => void onConfirm()}>confirm-archive</button>;
    },
}));

// The detail state's own restore lock is under test, so its downstream
// per-target lock is replaced by a pass-through that keeps the ownership check.
vi.mock('@/pages/shared/useRestoreWithFeedback', () => ({
    useRestoreWithFeedback: () => async ({ restore, isCurrent = () => true }: {
        restore: () => Promise<unknown>;
        isCurrent?: () => boolean;
    }) => {
        if (!isCurrent()) return false;
        await restore();
        return true;
    },
}));

function deferred() {
    let resolve!: () => void;
    const promise = new Promise<void>((accept) => { resolve = accept; });
    return { promise, resolve };
}

function archivedRecord(id: number) {
    return { id, name: `Record ${id}`, capabilities: { can_archive: false, can_update: false, can_restore: true } };
}

function start(element: ReactElement) {
    applyBootstrappedSession({ token: 'lock-session', user: mockAuthUser });
    const router = createMemoryRouter([{ path: '/threats/:id', element }], { initialEntries: ['/threats/7'] });
    render(<QueryClientProvider client={createTestQueryClient()}><RouterProvider router={router} /></QueryClientProvider>);
    return router;
}

describe('protected detail archive lock ownership', () => {
    const archive = vi.fn<(id: number, reason?: string) => Promise<unknown>>();

    function ShellHarness() {
        const resourceId = Number(useParams<{ id: string }>().id);
        const { openArchive, archiveDialog } = useProtectedDetailShell({
            entity: 'threat', namespace: 'threats', resource: { id: resourceId }, resourceId,
            targetName: `Record ${resourceId}`, loadOutcome: 'content', isRetrying: false,
            refresh: () => Promise.resolve(), archive, archiveReason: 'none',
        });
        return <>
            <h1>Record {resourceId}</h1>
            <button type="button" onClick={openArchive}>open-archive</button>
            {archiveDialog}
        </>;
    }

    beforeEach(() => {
        confirmations.clear();
        archive.mockReset();
    });

    it('keeps the current record archive locked when a stale record handler runs', async () => {
        const archiveB = deferred();
        archive.mockImplementation((id) => (id === 8 ? archiveB.promise : Promise.resolve()));
        const router = start(<ShellHarness />);
        await screen.findByRole('heading', { name: 'Record 7' });
        fireEvent.click(screen.getByRole('button', { name: 'open-archive' }));
        const staleConfirmA = [...confirmations.entries()].find(([message]) => message.includes('Record 7'))?.[1];
        expect(staleConfirmA).toBeDefined();

        await act(() => router.navigate('/threats/8'));
        await screen.findByRole('heading', { name: 'Record 8' });
        fireEvent.click(screen.getByRole('button', { name: 'open-archive' }));
        fireEvent.click(screen.getByRole('button', { name: 'confirm-archive' }));
        expect(archive.mock.calls.map(([id]) => id)).toEqual([8]);

        await act(async () => { await staleConfirmA?.(); });
        fireEvent.click(screen.getByRole('button', { name: 'confirm-archive' }));
        await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
        expect(archive.mock.calls.map(([id]) => id)).toEqual([8]);
        await act(async () => { archiveB.resolve(); await archiveB.promise; });
    });
});

describe('protected detail restore lock ownership', () => {
    const restore = vi.fn<(id: number) => Promise<unknown>>();
    const load = (id: number) => Promise.resolve(archivedRecord(id));

    function StateHarness() {
        const { resource, resourceId, restoreRecord } = useProtectedDetailState({
            mode: 'view', entity: 'threat', load, restore, name: (record) => record.name,
        });
        if (resource && resource.id === resourceId) restoreRecords.set(resource.id, restoreRecord);
        return resource ? <>
            <h1>{resource.name}</h1>
            <button type="button" onClick={() => void restoreRecord()}>restore</button>
        </> : null;
    }

    beforeEach(() => {
        restoreRecords.clear();
        restore.mockReset();
    });

    it('submits one restore for a double activation without relying on a downstream lock', async () => {
        const restoreA = deferred();
        restore.mockReturnValue(restoreA.promise);
        start(<StateHarness />);
        const button = await screen.findByRole('button', { name: 'restore' });
        act(() => { fireEvent.click(button); fireEvent.click(button); });
        await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
        expect(restore.mock.calls.map(([id]) => id)).toEqual([7]);
        await act(async () => { restoreA.resolve(); await restoreA.promise; });
    });

    it('keeps the current record restore locked when a stale record handler runs', async () => {
        const restoreB = deferred();
        restore.mockImplementation((id) => (id === 8 ? restoreB.promise : Promise.resolve()));
        const router = start(<StateHarness />);
        await screen.findByRole('heading', { name: 'Record 7' });
        const staleRestoreA = restoreRecords.get(7);
        expect(staleRestoreA).toBeDefined();

        await act(() => router.navigate('/threats/8'));
        await screen.findByRole('heading', { name: 'Record 8' });
        fireEvent.click(screen.getByRole('button', { name: 'restore' }));
        await waitFor(() => expect(restore.mock.calls.map(([id]) => id)).toEqual([8]));

        await act(async () => { await staleRestoreA?.(); });
        fireEvent.click(screen.getByRole('button', { name: 'restore' }));
        await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
        expect(restore.mock.calls.map(([id]) => id)).toEqual([8]);
        await act(async () => { restoreB.resolve(); await restoreB.promise; });
    });
});
