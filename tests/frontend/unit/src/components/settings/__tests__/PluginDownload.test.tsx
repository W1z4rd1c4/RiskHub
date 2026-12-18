import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { createTestQueryClient } from '@test/queryClient';
import i18n from '@/i18n';
import { PluginDownload } from '@/components/settings/PluginDownload';
import { connectedApplicationsApi as applications } from '@/services/connectedApplicationsApi';

const referenceId: string = crypto.randomUUID();

function example() {
    return {
        download_id: referenceId, account: 'Synthetic Employee', surface: 'codex' as const,
        filename: 'Risk_Summary.csv', expires_at: new Date(Date.now() + 300000).toISOString(),
        proof: 'a'.repeat(64),
    };
}

function open(reference = referenceId) {
    render(<MemoryRouter><QueryClientProvider client={createTestQueryClient()}>
        <PluginDownload account={7} reference={reference} />
    </QueryClientProvider></MemoryRouter>);
    return userEvent.setup();
}

describe('personal report collection', () => {
    afterEach(async () => {
        vi.restoreAllMocks();
        await i18n.changeLanguage('en');
    });

    it('shows the account and file before a single deliberate collection', async () => {
        const data = example();
        vi.spyOn(applications, 'inspectDownload').mockResolvedValue(data);
        const collect = vi.spyOn(applications, 'collect').mockResolvedValue();
        const user = open();
        expect(await screen.findByText('Risk_Summary.csv')).toBeVisible();
        expect(screen.getByText(/Synthetic Employee.*Codex/)).toBeVisible();
        expect(screen.queryByText(data.proof)).not.toBeInTheDocument();
        expect(collect).not.toHaveBeenCalled();
        await user.dblClick(screen.getByRole('button', { name: 'Download CSV' }));
        expect(await screen.findByText('Download started.')).toBeVisible();
        expect(collect).toHaveBeenCalledTimes(1);
        expect(collect).toHaveBeenCalledWith(data, expect.any(AbortSignal));
        expect(screen.queryByRole('button')).not.toBeInTheDocument();
    });

    it('cancels an outstanding transfer when leaving the requesting account', async () => {
        vi.spyOn(applications, 'inspectDownload').mockResolvedValue(example());
        const collect = vi.spyOn(applications, 'collect').mockImplementation(async (_, signal) => {
            await new Promise<void>(resolve => signal.addEventListener('abort', () => resolve(), { once: true }));
        });
        const view = render(<MemoryRouter><QueryClientProvider client={createTestQueryClient()}>
            <PluginDownload account={7} reference={referenceId} />
        </QueryClientProvider></MemoryRouter>);
        await userEvent.setup().click(await screen.findByRole('button', { name: 'Download CSV' }));
        await waitFor(() => expect(collect).toHaveBeenCalledTimes(1));
        const signal = collect.mock.calls[0][1];
        expect(signal.aborted).toBe(false);
        view.unmount();
        expect(signal.aborted).toBe(true);
    });

    it('does not fetch an invalid or ambiguous reference', async () => {
        const load = vi.spyOn(applications, 'inspectDownload');
        open('../file.csv');
        expect(await screen.findByRole('alert')).toHaveTextContent('unavailable');
        expect(load).not.toHaveBeenCalled();
    });

    it('does not show an expired report', async () => {
        vi.spyOn(applications, 'inspectDownload').mockResolvedValue({ ...example(), expires_at: new Date(0).toISOString() });
        open();
        expect(await screen.findByRole('alert')).toHaveTextContent('unavailable');
        expect(screen.queryByText('Risk_Summary.csv')).not.toBeInTheDocument();
        expect(screen.queryByRole('button')).not.toBeInTheDocument();
    });

    it('does not retry or display raw errors after a refused download', async () => {
        await i18n.changeLanguage('cs');
        vi.spyOn(applications, 'inspectDownload').mockResolvedValue(example());
        const collect = vi.spyOn(applications, 'collect').mockRejectedValue(new Error('private details'));
        const user = open();
        await user.click(await screen.findByRole('button', { name: 'Stáhnout CSV' }));
        await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('není dostupný'));
        expect(collect).toHaveBeenCalledTimes(1);
        expect(screen.queryByText(/private details/)).not.toBeInTheDocument();
        expect(screen.queryByRole('button')).not.toBeInTheDocument();
    });
});
