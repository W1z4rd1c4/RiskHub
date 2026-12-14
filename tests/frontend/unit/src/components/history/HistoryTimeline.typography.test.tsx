import { describe, expect, it } from 'vitest';

import { HistoryTimeline } from '@/components/history/HistoryTimeline';
import { renderWithoutProviders } from '@test/render';

/**
 * #181 criterion 3 / ui README typography roles: an operational timestamp is supporting
 * metadata (12px `text-xs`, sentence case), never the 11px uppercase `.text-eyebrow`
 * that ADR-015 D6 reserves for eyebrow labels.
 */
describe('HistoryTimeline timestamp typography', () => {
    it('renders each entry time at the 12px sentence-case metadata size, not as an eyebrow', () => {
        const { container } = renderWithoutProviders(
            <HistoryTimeline items={[{ id: 1, title: 'Value recorded', timestamp: '2026-07-01T08:00:00Z' }]} />,
        );

        const time = container.querySelector('time');
        expect(time).not.toBeNull();
        expect(time).toHaveTextContent(/\S/);
        expect(time).toHaveClass('text-xs');
        expect(time).not.toHaveClass('text-eyebrow');
        expect(time).not.toHaveClass('uppercase');
    });
});
