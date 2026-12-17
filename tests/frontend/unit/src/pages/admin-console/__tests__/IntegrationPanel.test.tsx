import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { createTestQueryClient } from '@test/queryClient';
import i18n from '@/i18n';
import { IntegrationPanel } from '@/pages/admin-console/sections/IntegrationPanel';
import { adminApi } from '@/services/adminApi';

const setup = {
    enabled: true, revision: 0, state: 'setup', reason: 'missing', version: 'test',
    workspace: null, candidate: null, checks: {}, can_approve: false, rehearsal: false,
} as const;

function renderPanel() {
    const client = createTestQueryClient();
    render(<QueryClientProvider client={client}><IntegrationPanel /></QueryClientProvider>);
    return userEvent.setup();
}

afterEach(async () => {
    vi.restoreAllMocks();
    await i18n.changeLanguage('en');
});

describe('AI Integration', () => {
    it('requires an explicit confirmation, supports cancellation and reflects the saved policy', async () => {
        vi.spyOn(adminApi, 'getIntegration').mockResolvedValue(setup);
        const change = vi.spyOn(adminApi, 'configureIntegration').mockResolvedValue({
            ...setup, enabled: false, state: 'disabled', revision: 1,
        });
        const user = renderPanel();
        const disable = await screen.findByRole('button', { name: 'Disable integration' });
        await user.click(disable);
        expect(await screen.findByText(/Disconnect everyone/)).toBeVisible();
        expect(change).not.toHaveBeenCalled();
        await user.keyboard('{Escape}');
        await waitFor(() => expect(screen.queryByText(/Disconnect everyone/)).not.toBeInTheDocument());
        expect(change).not.toHaveBeenCalled();
        await user.click(disable);
        await user.click((await screen.findAllByRole('button', { name: 'Disable integration' })).at(-1)!);
        expect(await screen.findByRole('button', { name: 'Enable integration' })).toBeVisible();
        expect(change.mock.calls[0][0]).toEqual({ action: 'disable', revision: 0 });
    });

    it('distinguishes a held release from a synthetic rehearsal in Czech', async () => {
        await i18n.changeLanguage('cs');
        vi.spyOn(adminApi, 'getIntegration').mockResolvedValue({
            ...setup, reason: 'qualification', rehearsal: true,
        });
        renderPanel();
        expect(await screen.findByText(/chybí schválení vydání/)).toBeVisible();
        expect(screen.getByText(/Pouze zkouška/)).toBeVisible();
        expect(screen.queryByRole('button', { name: /Schválit/ })).not.toBeInTheDocument();
    });

    it('localizes a single failed client check and withholds workspace approval', async () => {
        await i18n.changeLanguage('cs');
        vi.spyOn(adminApi, 'getIntegration').mockResolvedValue({
            ...setup, reason: 'verification', workspace: 'Synthetic',
            checks: { chatgpt: { callback: 'verified' }, codex: { callback: 'failed' } },
        });
        renderPanel();
        expect(await screen.findByText('Zapnuto · Vyžaduje nastavení')).toBeVisible();
        expect(screen.getByText('Vyžaduje opravu')).toBeVisible();
        expect(screen.getByText('Ověřeno')).toBeVisible();
        expect(screen.queryByText('Schválit pracovní prostor')).not.toBeInTheDocument();
    });
});

describe('Private connection controls', () => {
    it('does not request sensitive sections until opened and confirms a specific link', async () => {
        vi.spyOn(adminApi, 'getIntegration').mockResolvedValue(setup);
        const account = {
            connection: 'private-link', reference: 'RH-AFCB', account: 'Test Member', email: 'member@example.test',
            active: true, surface: 'codex', created_at: '2026-03-15T11:00:00Z', last_used: '2026-03-15T11:02:00Z',
        };
        const accounts = vi.spyOn(adminApi, 'getLinkedAccounts').mockResolvedValue([
            account, { ...account, connection: 'other-link', reference: 'RH-FCBA' },
        ]);
        const revoke = vi.spyOn(adminApi, 'revokeConnection').mockResolvedValue(undefined);
        const user = renderPanel();
        const open = await screen.findByRole('button', { name: 'Linked accounts' });
        expect(accounts).not.toHaveBeenCalled();
        await user.click(open);
        expect(await screen.findByText('RH-AFCB')).toBeVisible();
        expect(screen.queryByText('private-link')).not.toBeInTheDocument();
        await user.click(screen.getAllByRole('button', { name: 'Disconnect' })[0]);
        expect(await screen.findByText(/member@example.test · RH-AFCB/)).toBeVisible();
        await user.keyboard('{Escape}');
        expect(revoke).not.toHaveBeenCalled();
        await user.click(screen.getAllByRole('button', { name: 'Disconnect' })[1]);
        expect(await screen.findByText(/member@example.test · RH-FCBA/)).toBeVisible();
        await user.click((await screen.findAllByRole('button', { name: 'Disconnect' })).at(-1)!);
        await waitFor(() => expect(revoke).toHaveBeenCalledWith('other-link'));
        expect(revoke).toHaveBeenCalledTimes(1);
    });

    it('confirms the exact restriction revision and recovers from a conflict', async () => {
        vi.spyOn(adminApi, 'getIntegration').mockResolvedValue(setup);
        vi.spyOn(adminApi, 'getIntegrationLimits').mockResolvedValue({
            revision: 3, blocked: [], choices: ['data:read_only', 'module:risks', 'risks.get_risk'],
        });
        const save = vi.spyOn(adminApi, 'setIntegrationLimits').mockRejectedValue(new Error('Conflict'));
        const user = renderPanel();
        await user.click(await screen.findByRole('button', { name: 'Access limits' }));
        await user.click(await screen.findByRole('checkbox', { name: 'Block changes and exports' }));
        await user.click(screen.getByRole('button', { name: 'Save limits' }));
        expect(save).not.toHaveBeenCalled();
        await user.click((await screen.findAllByRole('button', { name: 'Save limits' })).at(-1)!);
        expect(await screen.findByText(/latest settings/)).toBeVisible();
        expect(save.mock.calls[0][0]).toEqual({ revision: 3, blocked: ['data:read_only'] });
    });

    it('renders the activity projection in Czech', async () => {
        await i18n.changeLanguage('cs');
        vi.spyOn(adminApi, 'getIntegration').mockResolvedValue(setup);
        vi.spyOn(adminApi, 'getIntegrationActivity').mockResolvedValue([{
            occurred_at: '2026-01-01T10:00:00Z', correlation: 'inspection-reference', reference: 'RH-AFCB',
            operation: 'tools.call', surface: 'codex', actor: 'Test Member', outcome: 'denied',
        }]);
        const user = renderPanel();
        await user.click(await screen.findByRole('button', { name: 'Aktivita pluginu' }));
        expect(await screen.findByText(/Požadavek nástroje · Zamítnuto/)).toBeVisible();
        expect(screen.getByText('inspection-reference')).toBeVisible();
    });
});
