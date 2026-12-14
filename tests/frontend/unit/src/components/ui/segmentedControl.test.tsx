import * as axe from 'axe-core';
import userEvent from '@testing-library/user-event';
import { createRef, useState } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { SegmentedControl, type SegmentedControlOption } from '@/components/ui/segmented-control';
import { renderWithoutProviders, screen, within } from '@test/render';

/**
 * #187 / audit 2026-09-30 §4.12: the segmented view control is the second selector
 * family next to content tabs. It switches a view setting (not a panel), so it is a
 * named group of `aria-pressed` toggle buttons, not a tablist; the selected state is
 * drawn from the `aria-pressed` attribute on theme tokens.
 */

type View = 'table' | 'grouped' | 'archived' | 'timeline';

const OPTIONS: ReadonlyArray<SegmentedControlOption<View>> = [
    { value: 'table', label: 'Table', testId: 'view-table' },
    { value: 'grouped', label: 'Grouped' },
    { value: 'archived', label: 'Archived', disabled: true },
    { value: 'timeline', label: 'Timeline' },
];

async function expectNoAxeViolations(node: Element): Promise<void> {
    const results = await axe.run(node, {
        runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'] },
        rules: { 'color-contrast': { enabled: false } },
    });
    expect(results.violations.map((violation) => violation.id)).toEqual([]);
}

function Harness({ onValueChange, size }: { onValueChange?: (value: View) => void; size?: 'default' | 'compact' }) {
    const [value, setValue] = useState<View>('table');
    return (
        <SegmentedControl
            aria-label="Register view"
            options={OPTIONS}
            value={value}
            size={size}
            onValueChange={(next) => {
                onValueChange?.(next);
                setValue(next);
            }}
            data-testid="register-view"
        />
    );
}

describe('SegmentedControl', () => {
    it('is a named group of aria-pressed toggle buttons, not a tablist', () => {
        renderWithoutProviders(<Harness />);
        const group = screen.getByRole('group', { name: 'Register view' });
        expect(group).toHaveAttribute('data-testid', 'register-view');
        expect(screen.queryByRole('tablist')).not.toBeInTheDocument();

        const buttons = within(group).getAllByRole('button');
        expect(buttons.map((button) => button.textContent)).toEqual(['Table', 'Grouped', 'Archived', 'Timeline']);
        expect(buttons.map((button) => button.getAttribute('aria-pressed'))).toEqual(['true', 'false', 'false', 'false']);
        expect(buttons.every((button) => button.getAttribute('type') === 'button')).toBe(true);
        expect(screen.getByTestId('view-table')).toBe(buttons[0]);
        expect(screen.getByRole('button', { name: 'Archived' })).toBeDisabled();
    });

    it('selects on click and reports every activation, including the pressed option', async () => {
        const user = userEvent.setup();
        const onValueChange = vi.fn<(value: View) => void>();
        renderWithoutProviders(<Harness onValueChange={onValueChange} />);

        await user.click(screen.getByRole('button', { name: 'Grouped' }));
        expect(screen.getByRole('button', { name: 'Grouped' })).toHaveAttribute('aria-pressed', 'true');
        expect(screen.getByRole('button', { name: 'Table' })).toHaveAttribute('aria-pressed', 'false');

        // Re-choosing the pressed option is still reported (LanguageSwitch supersedes a
        // still-loading switch this way); disabled options never are.
        await user.click(screen.getByRole('button', { name: 'Grouped' }));
        await user.click(screen.getByRole('button', { name: 'Archived' }));
        expect(onValueChange.mock.calls.map(([value]) => value)).toEqual(['grouped', 'grouped']);
    });

    it('keeps every enabled option in the Tab order and activates with Enter and Space', async () => {
        const user = userEvent.setup();
        renderWithoutProviders(<Harness />);

        await user.tab();
        expect(screen.getByRole('button', { name: 'Table' })).toHaveFocus();
        await user.tab();
        expect(screen.getByRole('button', { name: 'Grouped' })).toHaveFocus();
        await user.keyboard('{Enter}');
        expect(screen.getByRole('button', { name: 'Grouped' })).toHaveAttribute('aria-pressed', 'true');

        await user.tab();
        // The disabled option is skipped.
        expect(screen.getByRole('button', { name: 'Timeline' })).toHaveFocus();
        await user.keyboard(' ');
        expect(screen.getByRole('button', { name: 'Timeline' })).toHaveAttribute('aria-pressed', 'true');
    });

    it('moves focus (without selecting) with ArrowLeft / ArrowRight / Home / End, skipping disabled options', async () => {
        const user = userEvent.setup();
        const onValueChange = vi.fn<(value: View) => void>();
        renderWithoutProviders(<Harness onValueChange={onValueChange} />);

        screen.getByRole('button', { name: 'Table' }).focus();
        await user.keyboard('{ArrowRight}');
        expect(screen.getByRole('button', { name: 'Grouped' })).toHaveFocus();
        await user.keyboard('{ArrowRight}');
        expect(screen.getByRole('button', { name: 'Timeline' })).toHaveFocus();
        await user.keyboard('{ArrowRight}');
        expect(screen.getByRole('button', { name: 'Table' })).toHaveFocus();
        await user.keyboard('{ArrowLeft}');
        expect(screen.getByRole('button', { name: 'Timeline' })).toHaveFocus();
        await user.keyboard('{Home}');
        expect(screen.getByRole('button', { name: 'Table' })).toHaveFocus();
        await user.keyboard('{End}');
        expect(screen.getByRole('button', { name: 'Timeline' })).toHaveFocus();

        expect(onValueChange).not.toHaveBeenCalled();
        expect(screen.getByRole('button', { name: 'Table' })).toHaveAttribute('aria-pressed', 'true');
    });

    it('draws the selected, hover and focus states from aria-pressed on theme tokens', () => {
        renderWithoutProviders(<Harness />);
        const group = screen.getByRole('group', { name: 'Register view' });
        expect(group).toHaveClass('rounded-xl', 'bg-nested/60', 'p-1');

        for (const button of within(group).getAllByRole('button')) {
            // One recipe for every option; the state comes from the attribute, not a JS ternary.
            expect(button).toHaveClass(
                'aria-pressed:bg-accent',
                'aria-pressed:text-accent-foreground',
                'aria-pressed:shadow-sm',
                'hover:bg-tint/5',
                'focus-ring',
                'h-8',
                'rounded-md',
                'text-sm',
            );
            expect(button.className).not.toMatch(/\b(?:bg|text|border|shadow)-(?:white|black|slate|gray)\b/);
            expect(button.className).not.toMatch(/shadow-accent\//);
        }
        // Hover never paints the selected fill.
        const hoverClasses = screen.getByRole('button', { name: 'Grouped' }).className.split(/\s+/).filter((c) => c.startsWith('hover:'));
        expect(hoverClasses).not.toContain('hover:bg-accent');
    });

    it('offers the named compact density (32px frame)', () => {
        renderWithoutProviders(<Harness size="compact" />);
        expect(screen.getByRole('group', { name: 'Register view' })).toHaveClass('rounded-lg', 'p-0.5');
        expect(screen.getByRole('button', { name: 'Table' })).toHaveClass('h-7', 'text-xs', 'rounded-md');
    });

    it('can be named by a visible label, disabled as a whole, and forwards its ref', () => {
        const ref = createRef<HTMLDivElement>();
        renderWithoutProviders(
            <>
                <span id="lang-label">Language</span>
                <SegmentedControl
                    ref={ref}
                    aria-labelledby="lang-label"
                    options={[{ value: 'cs', label: 'CS' }, { value: 'en', label: 'EN' }]}
                    value="en"
                    onValueChange={() => undefined}
                    disabled
                />
            </>,
        );
        const group = screen.getByRole('group', { name: 'Language' });
        expect(ref.current).toBe(group);
        expect(within(group).getAllByRole('button').every((button) => (button as HTMLButtonElement).disabled)).toBe(true);
        expect(SegmentedControl.displayName).toBe('SegmentedControl');
    });

    it('has no structural axe violations', async () => {
        const { container } = renderWithoutProviders(<Harness />);
        await expectNoAxeViolations(container);
    });
});
