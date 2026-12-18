import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { DetailLoadUnavailableState } from '@/pages/detail/DetailLoadState';
import { renderWithoutProviders, screen } from '@test/render';

/**
 * Audit 2026-09-30 §4.7 (D14, AX-06): the unavailable-detail state uses the
 * shared `BackButton`, named by the destination label the page passes in.
 */
describe('DetailLoadUnavailableState', () => {
    it('renders the destination-labelled BackButton as a secondary button that calls onBack', async () => {
        const user = userEvent.setup({ delay: null });
        const onBack = vi.fn();
        renderWithoutProviders(<DetailLoadUnavailableState backLabel="Back to KRIs" onBack={onBack} />);

        const back = screen.getByRole('button', { name: 'Back to KRIs' });
        expect(back).toHaveAttribute('type', 'button');
        expect(back.className.split(/\s+/)).toContain('bg-secondary');
        expect(back.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
        expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();

        await user.click(back);
        expect(onBack).toHaveBeenCalledTimes(1);
    });

    it('offers Retry next to the back button when the page can retry', async () => {
        const user = userEvent.setup({ delay: null });
        const onRetry = vi.fn();
        renderWithoutProviders(
            <DetailLoadUnavailableState backLabel="Back to risks" onBack={vi.fn()} onRetry={onRetry} />,
        );

        await user.click(screen.getByRole('button', { name: 'Retry' }));
        expect(onRetry).toHaveBeenCalledTimes(1);
        expect(screen.getByRole('button', { name: 'Back to risks' })).toBeEnabled();
    });

    it('is the shared page ErrorState: one alert that holds the route h1, the copy and the actions (#191)', () => {
        renderWithoutProviders(<DetailLoadUnavailableState backLabel="Back to Issues" onBack={vi.fn()} onRetry={vi.fn()} />);

        const alert = screen.getByRole('alert');
        expect(alert).toHaveAttribute('data-testid', 'detail-load-unavailable');
        const heading = screen.getByRole('heading', { level: 1, name: 'Record unavailable' });
        expect(alert).toContainElement(heading);
        // NAV-01: the layout moves route focus to `[data-page-title]`; the state itself never takes focus.
        expect(heading).toHaveAttribute('data-page-title');
        expect(heading).toHaveAttribute('tabindex', '-1');
        expect(heading).not.toHaveFocus();
        expect(alert).toHaveTextContent('This record cannot be loaded right now. Try again or return to the register.');
        // Exactly one live region: the alert. No nested status/alert duplicates the announcement.
        expect(alert.querySelectorAll('[role="alert"], [role="status"], [aria-live]')).toHaveLength(0);
        const buttons = Array.from(alert.querySelectorAll('button')).map((button) => button.textContent?.trim());
        expect(buttons).toEqual(['Retry', 'Back to Issues']);
    });

    it('keeps Retry focusable but inert while a retry is in flight, so keyboard focus is not lost', async () => {
        const user = userEvent.setup({ delay: null });
        const onRetry = vi.fn();
        renderWithoutProviders(
            <DetailLoadUnavailableState backLabel="Back to KRIs" onBack={vi.fn()} onRetry={onRetry} isRetrying />,
        );

        const retry = screen.getByRole('button', { name: 'Retry' });
        expect(retry).not.toBeDisabled();
        expect(retry).toHaveAttribute('aria-disabled', 'true');
        expect(retry).toHaveAttribute('aria-busy', 'true');
        retry.focus();
        await user.keyboard('{Enter}');
        expect(onRetry).not.toHaveBeenCalled();
        expect(retry).toHaveFocus();
    });

    it('triggers Retry from the keyboard', async () => {
        const user = userEvent.setup({ delay: null });
        const onRetry = vi.fn();
        renderWithoutProviders(<DetailLoadUnavailableState backLabel="Back to Vendors" onBack={vi.fn()} onRetry={onRetry} />);

        await user.tab();
        expect(screen.getByRole('button', { name: 'Retry' })).toHaveFocus();
        await user.keyboard('{Enter}');
        expect(onRetry).toHaveBeenCalledTimes(1);
    });
});
