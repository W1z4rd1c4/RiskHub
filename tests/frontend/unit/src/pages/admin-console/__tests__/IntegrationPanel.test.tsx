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
    workspace: null, candidate: null, checks: {}, can_approve: false,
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
