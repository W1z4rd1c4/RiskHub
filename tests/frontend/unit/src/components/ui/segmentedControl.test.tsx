import * as axe from 'axe-core';
import userEvent from '@testing-library/user-event';
import { createRef, useState } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { SegmentedControl, type SegmentedControlOption, type SegmentedControlProps } from '@/components/ui/segmented-control';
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

/**
 * Compile-time pins (R2-S-g5), checked by `npm run typecheck:tests`: the group's accessible
 * name is required. Props with neither `aria-label` nor `aria-labelledby` must not be assignable
 * to `SegmentedControlProps`, while either one alone is. Making both optional turns
 * `NameRequired` into `false` and the `true` assignment below into a type error.
 */
type UnnamedProps = Omit<SegmentedControlProps<View>, 'aria-label' | 'aria-labelledby'>;
type NameRequired = UnnamedProps & { 'aria-label'?: undefined; 'aria-labelledby'?: undefined } extends SegmentedControlProps<View>
    ? false
    : true;
type AriaLabelSuffices = UnnamedProps & { 'aria-label': string } extends SegmentedControlProps<View> ? true : false;
type LabelledBySuffices = UnnamedProps & { 'aria-labelledby': string } extends SegmentedControlProps<View> ? true : false;
const groupNameContract: [NameRequired, AriaLabelSuffices, LabelledBySuffices] = [true, true, true];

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
        const user = userEvent.setup({ delay: null });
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
        const user = userEvent.setup({ delay: null });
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
        const user = userEvent.setup({ delay: null });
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

    it('keeps the selected fill under hover, as the selected content tab and the main register view switch do (R2-P1)', () => {
        // jsdom applies no Tailwind stylesheet and cannot evaluate `:hover`, so there is no
        // behavioural seam here: the rendered class contract is the only unit-level pin. The
        // computed colours are proven in the browser by theme-contrast-matrix.spec.ts
        // ("active register view settled hover background" = hsl(var(--accent))).
        renderWithoutProviders(<Harness />);
        const selected = screen.getByRole('button', { name: 'Table' });
        expect(selected).toHaveAttribute('aria-pressed', 'true');
        const selectedHover = selected.className.split(/\s+/).filter((c) => c.startsWith('aria-pressed:hover:'));
        expect(selectedHover.filter((c) => c.startsWith('aria-pressed:hover:bg-'))).toEqual(['aria-pressed:hover:bg-accent']);
        expect(selectedHover.filter((c) => c.startsWith('aria-pressed:hover:text-'))).toEqual(['aria-pressed:hover:text-accent-foreground']);
    });

    it('marks the selected option with a non-colour indicator that unselected options never draw (R2-P3)', async () => {
        // WCAG 1.4.1: the selection is also a shape (an inset bar under the label), not only the
        // accent fill. The indicator exists only in the aria-pressed state, so it follows the
        // selection; jsdom cannot render ::after, so the browser geometry is asserted in
        // ui-control-alignment.spec.ts and the attribute-driven recipe here.
        const user = userEvent.setup({ delay: null });
        renderWithoutProviders(<Harness />);
        const indicator = (button: HTMLElement) =>
            button.className.split(/\s+/).filter((c) => c.startsWith('aria-pressed:after:'));
        for (const button of within(screen.getByRole('group', { name: 'Register view' })).getAllByRole('button')) {
            expect(indicator(button)).toEqual(
                expect.arrayContaining(['aria-pressed:after:absolute', 'aria-pressed:after:h-0.5', 'aria-pressed:after:bg-current']),
            );
            // Unconditional pseudo-element classes would draw the bar on every option.
            expect(button.className.split(/\s+/).filter((c) => c.startsWith('after:'))).toEqual([]);
            expect(button).toHaveClass('relative');
        }
        await user.click(screen.getByRole('button', { name: 'Grouped' }));
        expect(screen.getByRole('button', { name: 'Grouped' })).toHaveAttribute('aria-pressed', 'true');
        expect(screen.getByRole('button', { name: 'Table' })).toHaveAttribute('aria-pressed', 'false');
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

    it('requires an accessible group name at the type level (R2-S-g5)', () => {
        // The assertion lives in the `groupNameContract` type annotation above; this keeps the
        // compile-time pin referenced from a running test.
        expect(groupNameContract).toEqual([true, true, true]);
    });

    it('has no structural axe violations', async () => {
        const { container } = renderWithoutProviders(<Harness />);
        await expectNoAxeViolations(container);
    });
});
