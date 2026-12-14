import { StrictMode, useState } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';

import { RiskQuickViewModal } from '@/components/RiskQuickViewModal';
import { riskHubKeys } from '@/lib/queryKeys';
import type { Risk } from '@/types/risk';
import { createTestQueryClient } from '@test/queryClient';
import { renderWithQueryClient, screen, userEvent, waitFor } from '@test/render';

/**
 * #188 keyboard evidence (regression): the Control overview opens the quick view
 * only after the linked risk has loaded, so the dialog used to mount already open,
 * never saw the linked-risk summary that opened it and dropped focus on `<body>` when
 * closed (reproduced under StrictMode, which the app renders in). Focus must return
 * to the summary's action.
 */

const risk = {
    id: 7,
    risk_id_code: 'RSK-007',
    name: 'Payment outage',
    process: 'Payments',
    risk_type: 'operational',
    description: 'Core payment rail unavailable.',
    gross_score: 12,
    net_score: 6,
    updated_at: '2026-09-01T10:00:00Z',
} as Risk;

function QuickViewOpener() {
    const [selected, setSelected] = useState<Risk | null>(null);
    const [isOpen, setIsOpen] = useState(false);
    return (
        <>
            <button
                type="button"
                onClick={() => {
                    // The risk arrives asynchronously, as on the Control overview.
                    window.setTimeout(() => {
                        setSelected(risk);
                        setIsOpen(true);
                    }, 0);
                }}
            >
                Open payment outage
            </button>
            <RiskQuickViewModal
                risk={selected}
                isOpen={isOpen}
                onClose={() => {
                    setIsOpen(false);
                    setSelected(null);
                }}
            />
        </>
    );
}

describe('RiskQuickViewModal focus restoration', () => {
    it('returns focus to the opener when the risk loads after activation', async () => {
        const user = userEvent.setup();
        const queryClient = createTestQueryClient();
        queryClient.setQueryData(riskHubKeys.thresholdsPublic(), { critical: 16, high: 10, medium: 5 });
        queryClient.setQueryData(riskHubKeys.publicRiskTypes(), []);
        // The app renders in StrictMode (main.tsx), whose development effect replay ran the
        // open shell's opener capture twice: the replayed capture lost the opener.
        renderWithQueryClient(<StrictMode><MemoryRouter><QuickViewOpener /></MemoryRouter></StrictMode>, { queryClient });

        const opener = screen.getByRole('button', { name: 'Open payment outage' });
        await user.tab();
        expect(opener).toHaveFocus();
        await user.keyboard('{Enter}');
        const dialog = await screen.findByRole('dialog', { name: 'Payment outage' });
        await waitFor(() => expect(dialog).toContainElement(document.activeElement as HTMLElement));

        await user.keyboard('{Escape}');
        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
        await waitFor(() => expect(opener).toHaveFocus());
    });
});
