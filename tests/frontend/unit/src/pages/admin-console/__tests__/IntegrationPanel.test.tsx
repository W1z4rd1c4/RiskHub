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

    it.each([
        ['en', 'Access limits', '0 restrictions selected', '1 restriction selected', '2 restrictions selected', '5 restrictions selected'],
        ['cs', 'Omezení přístupu', 'Vybráno 0 omezení', 'Vybráno 1 omezení', 'Vybrána 2 omezení', 'Vybráno 5 omezení'],
    ])('announces the full selection count in %s as access limits change', async (locale, title, zero, one, few, other) => {
        await i18n.changeLanguage(locale);
        vi.spyOn(adminApi, 'getIntegration').mockResolvedValue(setup);
        vi.spyOn(adminApi, 'getIntegrationLimits').mockResolvedValue({
            revision: 1, blocked: [],
            choices: ['data:read_only', 'data:identity_only', 'module:risks', 'risks.get_risk', 'module:controls'],
        });
        const user = renderPanel();
        await user.click(await screen.findByRole('button', { name: title }));
        const counter = await screen.findByText(zero);
        expect(counter).toHaveAttribute('aria-live', 'polite');
        const options = screen.getAllByRole('checkbox');
        await user.click(options[0]);
        expect(counter).toHaveTextContent(one);
        await user.click(options[1]);
        expect(counter).toHaveTextContent(few);
        for (const option of options.slice(2)) await user.click(option);
        expect(counter).toHaveTextContent(other);
    });

    it('finds Czech restriction names and technical identifiers while saving the original choices', async () => {
        await i18n.changeLanguage('cs');
        const policy = {
            revision: 6, blocked: ['module:vendors'],
            choices: ['module:vendors', 'vendors.get_vendor', 'vendors.create_vendor', 'reports.export_vendors'],
        };
        vi.spyOn(adminApi, 'getIntegration').mockResolvedValue(setup);
        vi.spyOn(adminApi, 'getIntegrationLimits').mockResolvedValue(policy);
        const save = vi.spyOn(adminApi, 'setIntegrationLimits').mockResolvedValue({ ...policy, revision: 7 });
        const user = renderPanel();
        await user.click(await screen.findByRole('button', { name: 'Omezení přístupu' }));
        const search = await screen.findByRole('searchbox');
        await user.click(screen.getByRole('checkbox', { name: 'Blokovat modul · Dodavatelé' }));
        expect(screen.getByRole('checkbox', { name: /Reporty · Exportovat report dodavatelů/ })).toBeVisible();
        await user.type(search, 'vytvorit dodavatele');
        const create = screen.getByRole('checkbox', { name: /Dodavatelé · Vytvořit dodavatele/ });
        await user.click(create);
        await user.clear(search);
        await user.type(search, 'VENDORS.GET_VENDOR');
        await user.click(screen.getByRole('checkbox', { name: /Dodavatelé · Zobrazit dodavatele/ }));
        await user.clear(search);
        await user.type(search, 'vytvořit');
        expect(screen.getByRole('checkbox')).toBeChecked();
        await user.click(screen.getByRole('button', { name: 'Uložit omezení' }));
        const review = await screen.findByRole('alertdialog');
        expect(review).toHaveTextContent(/Nová omezení .*Vytvořit dodavatele .*Zobrazit dodavatele/);
        expect(review).toHaveTextContent(/Odebíraná omezení .*Blokovat modul · Dodavatelé/);
        expect(review).not.toHaveTextContent('Exportovat report dodavatelů');
        expect(save).not.toHaveBeenCalled();
        await user.click((await screen.findAllByRole('button', { name: 'Uložit omezení' })).at(-1)!);
        expect(save.mock.calls[0][0]).toEqual({ revision: 6, blocked: ['vendors.create_vendor', 'vendors.get_vendor'] });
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

    it('keeps all events of one plan visible and reports their separate outcomes', async () => {
        vi.spyOn(adminApi, 'getIntegration').mockResolvedValue(setup);
        const entry = {
            occurred_at: '2026-01-01T10:00:00Z', correlation: 'same-plan', reference: 'RH-AFCB',
            operation: 'tools.call', surface: 'chatgpt', actor: 'Test Member',
        };
        vi.spyOn(adminApi, 'getIntegrationActivity').mockResolvedValue([
            { ...entry, outcome: 'complete' }, { ...entry, outcome: 'pending' }, { ...entry, outcome: 'applied' },
        ]);
        const errors = vi.spyOn(console, 'error');
        const user = renderPanel();
        await user.click(await screen.findByRole('button', { name: 'Plugin activity' }));
        expect(await screen.findAllByText('same-plan')).toHaveLength(3);
        expect(errors).not.toHaveBeenCalled();
        expect(screen.getByText(/Plan complete/)).toBeVisible();
        expect(screen.getByText(/Pending approval/)).toBeVisible();
        expect(screen.getByText(/Applied/)).toBeVisible();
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
        expect(screen.getByText(/Test Member · Codex/)).toBeVisible();
        expect(screen.getByText('inspection-reference')).toBeVisible();
    });
});
