import { useState } from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { CreatableCombobox } from '@/components/ui/CreatableCombobox';

function ComboboxHarness() {
    const [value, setValue] = useState('');

    return (
        <>
            <label id="main-process-label" htmlFor="main-process">Main Process</label>
            <CreatableCombobox
                id="main-process"
                aria-labelledby="main-process-label"
                aria-describedby={undefined}
                aria-invalid={undefined}
                aria-required
                value={value}
                suggestions={['Finance', 'Operations', 'Planning']}
                onValueChange={setValue}
                placeholder="Type or select existing..."
            />
            <button type="button">Outside control</button>
        </>
    );
}

describe('CreatableCombobox', () => {
    it('keeps input focus while keyboard users navigate and select ordered suggestions', async () => {
        const user = userEvent.setup({ delay: null });
        render(<ComboboxHarness />);

        const input = screen.getByRole('combobox', { name: 'Main Process' });
        expect(input).toHaveAttribute('aria-expanded', 'false');
        expect(input).not.toHaveAttribute('aria-controls');
        expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
        await user.click(input);

        expect(input).toHaveFocus();
        expect(input).toHaveAttribute('aria-autocomplete', 'list');
        expect(input).toHaveAttribute('aria-expanded', 'true');
        expect(input.getAttribute('aria-controls')).toBe(screen.getByRole('listbox').id);
        expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual([
            'Finance',
            'Operations',
            'Planning',
        ]);

        await user.keyboard('{ArrowUp}');
        expect(input.getAttribute('aria-activedescendant')).toBe(screen.getByRole('option', { name: 'Planning' }).id);

        await user.keyboard('{ArrowDown}{ArrowDown}');
        expect(input).toHaveFocus();
        expect(input.getAttribute('aria-activedescendant')).toBe(screen.getByRole('option', { name: 'Operations' }).id);

        const activeOptionId = input.getAttribute('aria-activedescendant');
        expect(fireEvent.keyDown(input, { key: 'Home' })).toBe(true);
        expect(input).toHaveAttribute('aria-activedescendant', activeOptionId);
        expect(fireEvent.keyDown(input, { key: 'End' })).toBe(true);
        expect(input).toHaveAttribute('aria-activedescendant', activeOptionId);

        await user.keyboard('{Enter}');
        expect(input).toHaveValue('Operations');
        expect(input).toHaveFocus();
        expect(input).toHaveAttribute('aria-expanded', 'false');
        expect(input).not.toHaveAttribute('aria-controls');
        expect(input).not.toHaveAttribute('aria-activedescendant');
        expect(screen.queryByRole('listbox')).not.toBeInTheDocument();

        await user.click(input);
        expect(screen.getByRole('listbox')).toBeVisible();
        await user.keyboard('{Escape}');
        expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
        expect(input).toHaveAttribute('aria-expanded', 'false');
        expect(input).not.toHaveAttribute('aria-controls');
        await user.click(input);
        expect(screen.getByRole('listbox')).toBeVisible();
        expect(input.getAttribute('aria-controls')).toBe(screen.getByRole('listbox').id);
    });

    it('filters without reordering, preserves free text on Escape and Tab, and never tabs into options', async () => {
        const user = userEvent.setup({ delay: null });
        render(<ComboboxHarness />);

        const input = screen.getByRole('combobox', { name: 'Main Process' });
        await user.click(input);
        await user.type(input, 'AN');

        expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual(['Finance', 'Planning']);
        for (const option of screen.getAllByRole('option')) {
            expect(option).toHaveAttribute('tabindex', '-1');
        }
        expect(input).not.toHaveAttribute('aria-activedescendant');

        await user.keyboard('{ArrowDown}');
        expect(input).toHaveAttribute('aria-activedescendant', screen.getByRole('option', { name: 'Finance' }).id);
        await user.keyboard('z');
        expect(input).toHaveValue('ANz');
        expect(input).not.toHaveAttribute('aria-activedescendant');
        expect(input).toHaveAttribute('aria-expanded', 'false');

        await user.clear(input);
        await user.type(input, 'an');
        await user.keyboard('{Escape}');
        expect(input).toHaveValue('an');
        expect(screen.queryByRole('listbox')).not.toBeInTheDocument();

        await user.click(input);
        await user.tab();
        expect(screen.getByRole('button', { name: 'Outside control' })).toHaveFocus();
        expect(input).toHaveValue('an');
        expect(screen.queryByRole('listbox')).not.toBeInTheDocument();

        await user.click(input);
        expect(screen.getByRole('listbox')).toBeVisible();
        await user.click(screen.getByRole('button', { name: 'Outside control' }));
        expect(input).toHaveValue('an');
        expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
    });

    it('selects a pointer suggestion without moving focus away from the input', async () => {
        const user = userEvent.setup({ delay: null });
        render(<ComboboxHarness />);

        const input = screen.getByRole('combobox', { name: 'Main Process' });
        await user.click(input);
        await user.click(screen.getByRole('option', { name: 'Finance' }));

        expect(input).toHaveValue('Finance');
        expect(input).toHaveFocus();
        expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
    });

    it('scrolls each Arrow-key active option into the visible popup region', async () => {
        const user = userEvent.setup({ delay: null });
        render(<ComboboxHarness />);

        const input = screen.getByRole('combobox', { name: 'Main Process' });
        await user.click(input);
        const finance = screen.getByRole('option', { name: 'Finance' });
        const operations = screen.getByRole('option', { name: 'Operations' });
        const financeScroll = vi.fn();
        const operationsScroll = vi.fn();
        finance.scrollIntoView = financeScroll;
        operations.scrollIntoView = operationsScroll;

        await user.keyboard('{ArrowDown}');
        expect(input).toHaveAttribute('aria-activedescendant', finance.id);
        expect(financeScroll).toHaveBeenCalledWith({ block: 'nearest' });
        expect(operationsScroll).not.toHaveBeenCalled();

        await user.keyboard('{ArrowDown}');
        expect(input).toHaveAttribute('aria-activedescendant', operations.id);
        expect(operationsScroll).toHaveBeenCalledWith({ block: 'nearest' });
    });

    it('closes only the open suggestion list on first Escape inside DialogShell and closes the dialog on second Escape', async () => {
        const { DialogShell } = await import('@/components/ui/dialog');
        const onClose = vi.fn();

        function DialogComboboxHarness() {
            const [open, setOpen] = useState(true);
            const [value, setValue] = useState('');
            return (
                <DialogShell
                    isOpen={open}
                    onClose={() => {
                        setOpen(false);
                        onClose();
                    }}
                    titleId="combo-dialog-title"
                >
                    <h2 id="combo-dialog-title">Edit process</h2>
                    <label id="dialog-process-label" htmlFor="dialog-process">Process</label>
                    <CreatableCombobox
                        id="dialog-process"
                        aria-labelledby="dialog-process-label"
                        aria-describedby={undefined}
                        aria-invalid={undefined}
                        aria-required={undefined}
                        value={value}
                        suggestions={['Finance', 'Operations', 'Planning']}
                        onValueChange={setValue}
                        createValueLabel="Use custom process"
                    />
                </DialogShell>
            );
        }

        const user = userEvent.setup({ delay: null });
        render(<DialogComboboxHarness />);

        const input = screen.getByRole('combobox', { name: 'Process' });
        await user.click(input);
        expect(screen.getByRole('listbox')).toBeVisible();

        // First Escape closes only the combobox suggestions, NOT the dialog.
        await user.keyboard('{Escape}');
        expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
        expect(onClose).not.toHaveBeenCalled();
        expect(screen.getByRole('dialog')).toBeInTheDocument();

        // Typing a non-matching free-entry value opens the hint overlay; Escape closes only the overlay.
        await user.type(input, 'Treasury');
        expect(screen.getByText('Use custom process')).toBeVisible();
        await user.keyboard('{Escape}');
        expect(screen.queryByText('Use custom process')).not.toBeInTheDocument();
        expect(onClose).not.toHaveBeenCalled();
        expect(screen.getByRole('dialog')).toBeInTheDocument();

        // Escape with the combobox overlay closed now closes the enclosing DialogShell.
        await user.keyboard('{Escape}');
        expect(onClose).toHaveBeenCalledTimes(1);
    });

    it('closes only the listbox and restores input focus when Escape is pressed inside the listbox inside DialogShell', async () => {
        const { DialogShell } = await import('@/components/ui/dialog');
        const onClose = vi.fn();

        function ListboxFocusHarness() {
            const [value, setValue] = useState('');
            return (
                <DialogShell isOpen onClose={onClose} titleId="listbox-dialog-title">
                    <h2 id="listbox-dialog-title">Edit process</h2>
                    <label id="listbox-process-label" htmlFor="listbox-process">Process</label>
                    <CreatableCombobox
                        id="listbox-process"
                        aria-labelledby="listbox-process-label"
                        aria-describedby={undefined}
                        aria-invalid={undefined}
                        aria-required={undefined}
                        value={value}
                        suggestions={['Finance', 'Operations']}
                        onValueChange={setValue}
                    />
                </DialogShell>
            );
        }

        const user = userEvent.setup({ delay: null });
        render(<ListboxFocusHarness />);

        const input = screen.getByRole('combobox', { name: 'Process' });
        await user.click(input);
        const listbox = screen.getByRole('listbox');
        fireEvent.keyDown(listbox, { key: 'Escape' });

        expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
        expect(onClose).not.toHaveBeenCalled();
        expect(input).toHaveFocus();
    });

    it('keeps the overlay closed when Escape restores focus from an option button inside the combobox container', async () => {
        const { DialogShell } = await import('@/components/ui/dialog');
        const onClose = vi.fn();

        function OptionFocusHarness() {
            const [value, setValue] = useState('');
            return (
                <DialogShell isOpen onClose={onClose} titleId="option-dialog-title">
                    <h2 id="option-dialog-title">Edit process</h2>
                    <label id="option-process-label" htmlFor="option-process">Process</label>
                    <CreatableCombobox
                        id="option-process"
                        aria-labelledby="option-process-label"
                        aria-describedby={undefined}
                        aria-invalid={undefined}
                        aria-required={undefined}
                        value={value}
                        suggestions={['Finance', 'Operations']}
                        onValueChange={setValue}
                    />
                </DialogShell>
            );
        }

        const user = userEvent.setup({ delay: null });
        render(<OptionFocusHarness />);

        const input = screen.getByRole('combobox', { name: 'Process' });
        await user.click(input);
        const financeOption = screen.getByRole('option', { name: 'Finance' });

        // Move focus off <input> onto an option button inside the combobox container.
        financeOption.focus();
        expect(financeOption).toHaveFocus();
        expect(screen.getByRole('listbox')).toBeVisible();

        // Dispatch Escape from the focused option: overlay must close and STAY closed while input regains focus.
        await user.keyboard('{Escape}');
        expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
        expect(input).toHaveAttribute('aria-expanded', 'false');
        expect(input).toHaveFocus();
        expect(onClose).not.toHaveBeenCalled();

        // Subsequent explicit click still opens the overlay normally (skipNextFocusOpenRef was consumed).
        await user.click(input);
        expect(screen.getByRole('listbox')).toBeVisible();
    });
});
