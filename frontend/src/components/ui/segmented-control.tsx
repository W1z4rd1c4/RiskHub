import * as React from 'react';
import { cva } from 'class-variance-authority';

import { cn } from '@/lib/utils';

/**
 * Segmented view control (#187, audit 2026-09-30 §4.12): the second selector
 * family next to the content tabs in `tabs.tsx`. It changes a view setting or a
 * filter of the content already on screen (register table/grouped view, activity
 * view mode, a role filter, the language), so it is a named `role="group"` of
 * `aria-pressed` toggle buttons, never a tablist with panels.
 *
 * - The frame matches the control heights: `default` is a 40px group (32px /
 *   10px-radius options in a 4px inset), `compact` the named 32px density (28px
 *   options in a 2px inset), so it lines up with inputs and buttons in a row.
 * - The selected option is drawn from `aria-pressed` on theme tokens (filled
 *   `bg-accent` + `shadow-sm` on the `bg-nested/60` track) plus a non-colour
 *   cue: a 2px inset bar in the label colour under the label (WCAG 1.4.1).
 *   Hover tints unselected options only; the selected fill stays `bg-accent`
 *   under hover. The type, icon size, hover tint, `focus-ring` and disabled
 *   tokens are the ones the content tabs in `tabs.tsx` use, so the two families
 *   differ only in how selection is drawn (a filled option with an inset bar
 *   here, an accent underline on a divider there).
 * - Every enabled option is a Tab stop and activates with Enter / Space;
 *   ArrowLeft / ArrowRight / Home / End move focus between enabled options
 *   without changing the selection.
 * - `onValueChange` reports every activation, including the pressed option, so
 *   a caller can supersede a pending change by choosing the current value again.
 */
const segmentedControlVariants = cva('inline-flex max-w-full flex-wrap items-center bg-nested/60', {
    variants: {
        size: {
            default: 'gap-1 rounded-xl p-1',
            compact: 'gap-0.5 rounded-lg p-0.5',
        },
    },
    defaultVariants: { size: 'default' },
});

const segmentedOptionVariants = cva(
    [
        'relative inline-flex shrink-0 items-center justify-center gap-2 whitespace-nowrap font-semibold transition-colors focus-ring',
        'text-muted-foreground hover:bg-tint/5 hover:text-foreground',
        'aria-pressed:bg-accent aria-pressed:text-accent-foreground aria-pressed:shadow-sm',
        'aria-pressed:hover:bg-accent aria-pressed:hover:text-accent-foreground',
        'aria-pressed:after:absolute aria-pressed:after:inset-x-3 aria-pressed:after:bottom-1 aria-pressed:after:h-0.5 aria-pressed:after:rounded-full aria-pressed:after:bg-current',
        'disabled:cursor-not-allowed disabled:opacity-50',
        '[&_svg]:pointer-events-none [&_svg]:size-4 [&_svg]:shrink-0',
    ],
    {
        variants: {
            size: {
                default: 'h-8 rounded-md px-4 text-sm',
                compact: 'h-7 rounded-md px-3 text-xs',
            },
        },
        defaultVariants: { size: 'default' },
    },
);

export type SegmentedControlSize = 'default' | 'compact';

export interface SegmentedControlOption<T extends string> {
    value: T;
    /** Translated, visible label (also the option's accessible name). */
    label: React.ReactNode;
    disabled?: boolean;
    testId?: string;
}

interface SegmentedControlBaseProps<T extends string> {
    options: ReadonlyArray<SegmentedControlOption<T>>;
    /** The selected option; no option is pressed when it matches none. */
    value: T;
    onValueChange: (value: T) => void;
    size?: SegmentedControlSize;
    /** Disables every option (an in-flight change, a read-only form). */
    disabled?: boolean;
    className?: string;
    'data-testid'?: string;
}

/** The group always needs an accessible name: a translated `aria-label` or a visible label's id. */
export type SegmentedControlProps<T extends string> = SegmentedControlBaseProps<T> &
    (
        | { 'aria-label': string; 'aria-labelledby'?: undefined }
        | { 'aria-label'?: undefined; 'aria-labelledby': string }
    );

const NAVIGATION_KEYS = new Set(['ArrowLeft', 'ArrowRight', 'Home', 'End']);

function SegmentedControlInner<T extends string>(
    {
        options,
        value,
        onValueChange,
        size = 'default',
        disabled = false,
        className,
        'data-testid': testId,
        'aria-label': ariaLabel,
        'aria-labelledby': ariaLabelledBy,
    }: SegmentedControlProps<T>,
    ref: React.ForwardedRef<HTMLDivElement>,
) {
    const onKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>) => {
        const group = event.currentTarget.parentElement;
        if (!NAVIGATION_KEYS.has(event.key) || !group) return;
        const enabled = Array.from(group.querySelectorAll<HTMLButtonElement>(':scope > button:not(:disabled)'));
        const current = enabled.indexOf(event.currentTarget);
        if (current === -1) return;
        event.preventDefault();
        const last = enabled.length - 1;
        const next =
            event.key === 'Home' ? 0
                : event.key === 'End' ? last
                    : event.key === 'ArrowRight' ? (current + 1) % enabled.length
                        : (current - 1 + enabled.length) % enabled.length;
        enabled[next].focus();
    };

    return (
        <div
            ref={ref}
            role="group"
            aria-label={ariaLabel}
            aria-labelledby={ariaLabelledBy}
            data-testid={testId}
            className={cn(segmentedControlVariants({ size }), className)}
        >
            {options.map((option) => (
                <button
                    key={option.value}
                    type="button"
                    aria-pressed={option.value === value}
                    disabled={disabled || option.disabled}
                    data-testid={option.testId}
                    onClick={() => onValueChange(option.value)}
                    onKeyDown={onKeyDown}
                    className={segmentedOptionVariants({ size })}
                >
                    {option.label}
                </button>
            ))}
        </div>
    );
}

/** Generic `forwardRef`: keeps `T` inferred from `options` / `value` at the call site. */
const SegmentedControl = React.forwardRef(SegmentedControlInner) as (<T extends string>(
    props: SegmentedControlProps<T> & { ref?: React.Ref<HTMLDivElement> },
) => React.ReactElement) & { displayName?: string };
SegmentedControl.displayName = 'SegmentedControl';

export { SegmentedControl };
