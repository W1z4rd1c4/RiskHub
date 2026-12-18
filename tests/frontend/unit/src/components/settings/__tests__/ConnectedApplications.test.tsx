import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { createTestQueryClient } from '@test/queryClient';
import i18n from '@/i18n';
import { ConnectedApplications } from '@/components/settings/ConnectedApplications';
import { connectedApplicationsApi as applications } from '@/services/connectedApplicationsApi';

const account = { account: 'Test Member', pending: null, connections: [], available: true };
const record = {
    connection: 'private-reference', reference: 'RH-AFCB', active: true, reauthenticate: false, surface: 'codex' as const,
    created_at: '2026-03-15T11:00:00Z', last_used: '2026-03-15T11:00:15Z', permissions: ['risks:read'],
};

function openPanel() {
    render(<QueryClientProvider client={createTestQueryClient()}>
        <ConnectedApplications account={7} />
    </QueryClientProvider>);
    return userEvent.setup();
}

afterEach(async () => {
    vi.restoreAllMocks();
    await i18n.changeLanguage('en');
});

describe('Connected applications', () => {
    it.each([true, false])('keeps the web consent decision explicit and bound to the displayed request (%s)', async (approve) => {
        vi.spyOn(applications, 'list').mockResolvedValue({ ...account, pending: { workspace: 'Synthetic', request_id: 'request' } });
        const decide = vi.spyOn(applications, 'decide').mockResolvedValue(undefined);
        const user = openPanel();
        expect(await screen.findByText('Connect to Synthetic?')).toBeVisible();
        expect(screen.getByText(/Information returned in a conversation reaches OpenAI/)).toBeVisible();
        expect(decide).not.toHaveBeenCalled();
        await user.click(screen.getByRole('button', { name: approve ? 'Connect account' : 'Cancel' }));
        await waitFor(() => expect(decide).toHaveBeenCalledWith('request', approve));
    });

    it('can disconnect one active link without revealing internal references or ending other sessions', async () => {
        vi.spyOn(applications, 'list').mockResolvedValue({ ...account, connections: [
            record, { ...record, connection: 'old-reference', active: false },
        ] });
        const unlink = vi.spyOn(applications, 'disconnect').mockResolvedValue(undefined);
        const everywhere = vi.spyOn(applications, 'signOutEverywhere').mockResolvedValue(undefined);
        const user = openPanel();
        const disconnect = await screen.findByRole('button', { name: 'Disconnect application' });
        expect(screen.queryByText(/private-reference|old-reference/)).not.toBeInTheDocument();
        await user.click(disconnect);
        expect(await screen.findByText(/Your other applications/)).toBeVisible();
        expect(unlink).not.toHaveBeenCalled();
        await user.click((await screen.findAllByRole('button', { name: 'Disconnect application' })).at(-1)!);
        await waitFor(() => expect(unlink).toHaveBeenCalledWith('private-reference'));
        expect(everywhere).not.toHaveBeenCalled();
    });

    it('keeps all links intact when Czech sign out everywhere is cancelled', async () => {
        await i18n.changeLanguage('cs');
        vi.spyOn(applications, 'list').mockResolvedValue(account);
        const everywhere = vi.spyOn(applications, 'signOutEverywhere').mockResolvedValue(undefined);
        const user = openPanel();
        await user.click(await screen.findByRole('button', { name: 'Odhlásit se ze všech zařízení' }));
        expect(await screen.findByText(/Ukončit všechny webové relace/)).toBeVisible();
        await user.keyboard('{Escape}');
        await waitFor(() => expect(screen.queryByText(/Ukončit všechny webové relace/)).not.toBeInTheDocument());
        expect(everywhere).not.toHaveBeenCalled();
    });
});
