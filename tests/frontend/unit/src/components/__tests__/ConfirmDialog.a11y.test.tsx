import { render, screen, waitFor, within } from '@testing-library/react';
import { userEvent } from '@testing-library/user-event';
import type { HTMLAttributes, ReactNode } from 'react';
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { ConfirmDialog } from '@/components/ConfirmDialog';

vi.mock('framer-motion', () => ({
    AnimatePresence: ({ children }: { children: ReactNode }) => <>{children}</>,
    motion: {
        div: ({ children, ...props }: HTMLAttributes<HTMLDivElement>) => <div {...props}>{children}</div>,
    },
}));

const ICON_INTENTS = [
    { intent: 'delete', token: 'destructive' },
    { intent: 'revoke', token: 'warning' },
    { intent: 'generic', token: 'info' },
] as const;

function renderConfirmDialog(overrides: Partial<Parameters<typeof ConfirmDialog>[0]> = {}) {
    const props = {
        isOpen: true,
        onClose: vi.fn(),
        onConfirm: vi.fn(),
        title: 'Delete control evidence',
        message: 'This removes the uploaded evidence from the control.',
        confirmLabel: 'Delete evidence',
        cancelLabel: 'Keep evidence',
        ...overrides,
    };

    const result = render(<ConfirmDialog {...props} />);
    return { ...result, props };
}

function ControlledConfirmDialog({ onClose }: { onClose: () => void }) {
    const [isOpen, setIsOpen] = useState(false);

    return (
        <>
            <button type="button" onClick={() => setIsOpen(true)}>
                Open delete confirmation
            </button>
            <ConfirmDialog
                isOpen={isOpen}
                onClose={() => {
                    setIsOpen(false);
                    onClose();
                }}
                onConfirm={vi.fn()}
                title="Delete control evidence"
                message="This removes the uploaded evidence from the control."
                confirmLabel="Delete evidence"
                cancelLabel="Keep evidence"
            />
        </>
    );
}

describe('ConfirmDialog accessibility', () => {
    it('retains the exact rationale through pending and failure, then clears after the owner closes', async () => {
        const user = userEvent.setup({ delay: null });
        const onConfirm = vi.fn();
        const { rerender } = render(
            <ConfirmDialog
                isOpen
                onClose={vi.fn()}
                onConfirm={onConfirm}
                title="Archive Asset"
                message="Archive Payments platform?"
                confirmLabel="Archive"
                isLoading={false}
                reason="required"
                reasonLabel="Request reason"
            />,
        );

        const reason = screen.getByRole('textbox', { name: /Request reason/ });
        await user.type(reason, '  Exact governed rationale  ');
        await user.click(screen.getByRole('button', { name: 'Archive' }));

        expect(onConfirm).toHaveBeenCalledWith('  Exact governed rationale  ');
        expect(reason).toHaveValue('  Exact governed rationale  ');

        rerender(
            <ConfirmDialog
                isOpen
                onClose={vi.fn()}
                onConfirm={onConfirm}
                title="Archive Asset"
                message="Archive Payments platform?"
                confirmLabel="Archive"
                isLoading
                reason="required"
                reasonLabel="Request reason"
            />,
        );
        expect(reason).toBeDisabled();
        expect(reason).toHaveValue('  Exact governed rationale  ');

        rerender(
            <ConfirmDialog
                isOpen
                onClose={vi.fn()}
                onConfirm={onConfirm}
                title="Archive Asset"
                message="Archive Payments platform?"
                confirmLabel="Archive"
                isLoading={false}
                errorText="Archive failed"
                reason="required"
                reasonLabel="Request reason"
            />,
        );
        expect(reason).toBeEnabled();
        expect(reason).toHaveValue('  Exact governed rationale  ');

        rerender(
            <ConfirmDialog
                isOpen={false}
                onClose={vi.fn()}
                onConfirm={onConfirm}
                title="Archive Asset"
                message="Archive Payments platform?"
                confirmLabel="Archive"
                reason="required"
                reasonLabel="Request reason"
            />,
        );
        rerender(
            <ConfirmDialog
                isOpen
                onClose={vi.fn()}
                onConfirm={onConfirm}
                title="Archive Asset"
                message="Archive Payments platform?"
                confirmLabel="Archive"
                reason="required"
                reasonLabel="Request reason"
            />,
        );
        expect(screen.getByRole('textbox', { name: /Request reason/ })).toHaveValue('');
    });

    it('renders through a portal as a labelled modal dialog with a described body, accessible close button, and backdrop close', async () => {
        const user = userEvent.setup({ delay: null });
        const { container, props } = renderConfirmDialog();

        expect(container.firstChild).toBeNull();

        const dialog = screen.getByRole('alertdialog', { name: 'Delete control evidence' });
        expect(dialog).toHaveAttribute('aria-modal', 'true');
        expect(dialog).toHaveAccessibleDescription('This removes the uploaded evidence from the control.');
        expect(within(dialog).getByRole('button', { name: 'Close' })).toBeInTheDocument();

        const backdrop = document.body.querySelector('[data-dialog-backdrop]');
        expect(backdrop).toBeInTheDocument();
        await user.click(backdrop as Element);
        expect(props.onClose).toHaveBeenCalledTimes(1);
    });

    it('moves initial focus into the dialog, traps Tab and Shift+Tab, closes with Escape, and restores opener focus', async () => {
        const user = userEvent.setup({ delay: null });
        const onClose = vi.fn();
        render(<ControlledConfirmDialog onClose={onClose} />);

        const opener = screen.getByRole('button', { name: 'Open delete confirmation' });
        await user.click(opener);

        const dialog = screen.getByRole('alertdialog', { name: 'Delete control evidence' });
        const closeButton = within(dialog).getByRole('button', { name: 'Close' });
        const confirmButton = within(dialog).getByRole('button', { name: 'Delete evidence' });

        await waitFor(() => expect(confirmButton).toHaveFocus());

        await user.tab();
        expect(closeButton).toHaveFocus();

        await user.tab({ shift: true });
        expect(confirmButton).toHaveFocus();

        await user.keyboard('{Escape}');

        expect(onClose).toHaveBeenCalledTimes(1);
        await waitFor(() => expect(opener).toHaveFocus());
        expect(screen.queryByRole('alertdialog', { name: 'Delete control evidence' })).not.toBeInTheDocument();
    });

    it('keeps every close path disabled while loading', async () => {
        const user = userEvent.setup({ delay: null });
        const { props } = renderConfirmDialog({ isLoading: true });

        const dialog = screen.getByRole('alertdialog', { name: 'Delete control evidence' });
        expect(within(dialog).getByRole('button', { name: 'Close' })).toBeDisabled();
        expect(within(dialog).getByRole('button', { name: 'Keep evidence' })).toBeDisabled();
        expect(within(dialog).getByRole('button', { name: /Loading/ })).toHaveAttribute('aria-busy', 'true');

        await user.keyboard('{Escape}');
        expect(props.onClose).not.toHaveBeenCalled();

        const backdrop = document.body.querySelector('[data-dialog-backdrop]');
        expect(backdrop).toBeInTheDocument();
        await user.click(backdrop as Element);
        expect(props.onClose).not.toHaveBeenCalled();
    });

    it('uses the semantic destructive token pair for the delete action', () => {
        renderConfirmDialog({ intent: 'delete' });

        const confirmButton = screen.getByRole('button', { name: 'Delete evidence' });
        expect(confirmButton).toHaveClass('bg-destructive', 'text-destructive-foreground');
        expect(confirmButton.className).not.toMatch(/bg-\[#|text-\[#/);
    });

    it('uses the semantic warning token pair for the revoke action', () => {
        renderConfirmDialog({ intent: 'revoke', confirmLabel: 'Continue anyway' });

        const confirmButton = screen.getByRole('button', { name: 'Continue anyway' });
        expect(confirmButton).toHaveClass('bg-warning', 'hover:bg-warning/90', 'text-warning-foreground');
        expect(confirmButton).not.toHaveClass('text-white');
    });

    // Token contrast across default/dark/light themes is owned by
    // design-system/statusTokenContrast.test.ts; this suite verifies the component wiring.
    it.each(ICON_INTENTS)(
        'uses only the full semantic icon pair for the $intent intent',
        ({ intent, token }) => {
            renderConfirmDialog({ intent });

            const dialog = screen.getByRole('alertdialog', { name: 'Delete control evidence' });
            const icon = dialog.querySelector<SVGElement>('svg.h-6.w-6');
            expect(icon).toBeInTheDocument();
            expect(icon?.parentElement).toHaveClass(`bg-${token}`);
            expect(icon).toHaveClass(`text-${token}-foreground`);
            expect(icon?.parentElement).not.toHaveClass(`bg-${token}/20`);
            expect(icon).not.toHaveClass(`text-${token}`);
        },
    );
});
