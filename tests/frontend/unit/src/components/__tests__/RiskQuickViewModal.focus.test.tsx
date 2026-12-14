import { StrictMode, useState } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { RiskQuickViewModal } from '@/components/RiskQuickViewModal';
import { riskHubKeys } from '@/lib/queryKeys';
import type { Risk } from '@/types/risk';
import { createTestQueryClient } from '@test/queryClient';
import { act, fireEvent, renderWithQueryClient, screen } from '@test/render';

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

/**
 * Deterministic (C1-g1): the opener's async load, the dialog's initial-focus tasks and the
 * close-time focus restoration are zero/short `setTimeout` tasks. The earlier version polled them
 * with a wall-clock `waitFor`, and whether it caught the regression depended on how StrictMode's
 * effect replay interleaved with those tasks. This version fakes the timers, drives each step
 * synchronously and runs the tasks explicitly. Focus leaves the opener while the risk loads (the
 * linked-risk summary re-renders), so only a shell that stayed mounted while closed, recording the
 * opener, can return focus to it; a shell first mounted already open would capture `<body>`. The real
 * keyboard path (Tab, Enter, Escape) is measured in the browser.
 */
const runTimers = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });

describe('RiskQuickViewModal focus restoration', () => {
    afterEach(() => {
        vi.useRealTimers();
    });

    it('returns focus to the opener when the risk loads after activation', () => {
        vi.useFakeTimers();
        const queryClient = createTestQueryClient();
        queryClient.setQueryData(riskHubKeys.thresholdsPublic(), { critical: 16, high: 10, medium: 5 });
        queryClient.setQueryData(riskHubKeys.publicRiskTypes(), []);
        // The app renders in StrictMode (main.tsx), whose development effect replay ran the
        // open shell's opener capture twice: the replayed capture lost the opener.
        renderWithQueryClient(<StrictMode><MemoryRouter><QuickViewOpener /></MemoryRouter></StrictMode>, { queryClient });

        const opener = screen.getByRole('button', { name: 'Open payment outage' });
        act(() => { opener.focus(); });
        expect(opener).toHaveFocus();
        fireEvent.click(opener);
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        // While the risk loads, focus leaves the opener.
        act(() => { opener.blur(); });
        expect(document.body).toHaveFocus();
        // The risk arrives (zero-delay task), then the dialog's initial-focus tasks (0 ms and the
        // 50 ms guard) move focus inside it.
        runTimers(0);
        const dialog = screen.getByRole('dialog', { name: 'Payment outage' });
        runTimers(50);
        expect(dialog).toContainElement(document.activeElement as HTMLElement);

        fireEvent.keyDown(document.activeElement as HTMLElement, { key: 'Escape' });
        runTimers(0);
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        expect(opener).toHaveFocus();
    });
});
