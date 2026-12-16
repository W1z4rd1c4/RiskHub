import * as React from "react"
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue,
} from "./select"
import { cn } from "@/lib/utils"
import { useTranslation } from "@/i18n/hooks"

export interface SelectOption {
    value: string
    label: string
    /** Short display value when option labels contain menu-only context such as counts. */
    triggerLabel?: string
    disabled?: boolean
}

interface ThemedSelectBaseProps {
    value: string
    onValueChange: (value: string) => void
    options: SelectOption[]
    placeholder?: string
    className?: string
    disabled?: boolean
    /** Show empty option that clears selection */
    allowEmpty?: boolean
    emptyLabel?: string
    showTriggerLabel?: boolean
    triggerTestId?: string
    contentTestId?: string
    optionTestIdPrefix?: string
    /** Ref to the focusable select trigger (used by focus-first-invalid forms). */
    triggerRef?: React.Ref<HTMLButtonElement>
    /** Control id (owned by `Field` when wrapped). */
    id?: string
    /** Id(s) of help/error text (wired by `Field`). */
    "aria-describedby"?: string
    /** Invalid-state flag (wired by `Field`); also drives the error visual. */
    "aria-invalid"?: React.AriaAttributes["aria-invalid"]
    /** Required-state flag (wired by `Field`). */
    "aria-required"?: React.AriaAttributes["aria-required"]
}

interface ThemedSelectNameProps {
    /** Accessible name when no visible label is associated (filter bars). */
    triggerAriaLabel?: string
    /**
     * Id(s) of the visible label(s) associated with this control. When set, the
     * fallback `aria-label` is suppressed so the visible label is the accessible
     * name (FR-P2a-4 / spec N13 — no fallback label overrides a real label).
     */
    "aria-labelledby"?: string
}

/**
 * Props of a named select (audit §4.8, AX-04): `triggerAriaLabel` **or**
 * `aria-labelledby` is required. Spreading `Field`'s render-prop supplies
 * `aria-labelledby`.
 */
export type ThemedSelectProps = ThemedSelectBaseProps & (
    | { triggerAriaLabel: string; "aria-labelledby"?: string }
    | { triggerAriaLabel?: string; "aria-labelledby": string }
)

/**
 * Legacy props: no name source, so the placeholder doubles as the accessible
 * name and the visible label disappears once a value is picked (AX-04).
 */
export type UnnamedThemedSelectProps = ThemedSelectBaseProps & ThemedSelectNameProps

// Radix UI Select doesn't allow empty string values (uses "" to clear selection).
// We use this sentinel value internally and translate to/from "" for the consumer.
const EMPTY_SENTINEL = "__EMPTY__"

/**
 * Convenience wrapper around the Radix Select primitives.
 * Provides a simple value + options API while maintaining full theme support.
 * Name it with `Field` (`aria-labelledby`) or `triggerAriaLabel`.
 */
export function ThemedSelect(props: ThemedSelectProps): React.JSX.Element
/**
 * @deprecated Name the select: wrap it in `Field` (spread its render-prop) or
 * pass `triggerAriaLabel` (audit §4.8, AX-04). Unnamed call sites migrate
 * with their module in Phase 3; this overload is deleted afterwards.
 */
export function ThemedSelect(props: UnnamedThemedSelectProps): React.JSX.Element
export function ThemedSelect({
    value,
    onValueChange,
    options,
    placeholder,
    triggerAriaLabel,
    className,
    disabled = false,
    allowEmpty = false,
    emptyLabel,
    showTriggerLabel = false,
    triggerTestId,
    contentTestId,
    optionTestIdPrefix,
    triggerRef,
    id,
    "aria-labelledby": ariaLabelledby,
    "aria-describedby": ariaDescribedby,
    "aria-invalid": ariaInvalid,
    "aria-required": ariaRequired,
}: UnnamedThemedSelectProps): React.JSX.Element {
    const { t } = useTranslation('common')
    const resolvedPlaceholder = placeholder ?? t('actions.select')
    const resolvedEmptyLabel = emptyLabel ?? t('labels.all')

    // FR-P2a-4 / N13: a visible label associated via `aria-labelledby` MUST win
    // over the fallback `aria-label`. Only fall back to an explicit
    // `triggerAriaLabel` or the placeholder when no visible label is associated —
    // this preserves the accessible name for the ~95 existing call sites (which
    // pass neither) while fixing the repeated-"Not set"/placeholder name defect.
    const resolvedTriggerAriaLabel = ariaLabelledby
        ? undefined
        : (triggerAriaLabel ?? resolvedPlaceholder)

    // Radix shows the placeholder only for an empty value. Use the sentinel
    // only when there is a matching selectable empty item.
    const internalValue = allowEmpty && value === "" ? EMPTY_SENTINEL : value

    // Handle value change, translating sentinel back to ""
    const handleValueChange = (newValue: string) => {
        onValueChange(newValue === EMPTY_SENTINEL ? "" : newValue)
    }

    // Build options list with optional empty option (using sentinel)
    const allOptions = React.useMemo(() => {
        if (allowEmpty) {
            return [{ value: EMPTY_SENTINEL, label: resolvedEmptyLabel }, ...options]
        }
        return options
    }, [options, allowEmpty, resolvedEmptyLabel])

    // #186 c5: a long selected value (a "Name — email · Department" owner, a long Czech label)
    // may truncate inside a fixed-width trigger; the trigger's title keeps the full value
    // available on hover and to assistive technology.
    const selectedOption = allOptions.find((option) => option.value === internalValue)
    const selectedLabel = selectedOption?.triggerLabel ?? selectedOption?.label

    const optionTestIdForValue = (optionValue: string): string | undefined => {
        if (!optionTestIdPrefix) {
            return undefined
        }
        const normalized = optionValue === EMPTY_SENTINEL ? "empty" : optionValue
        return `${optionTestIdPrefix}-${normalized}`
    }

    return (
        <Select value={internalValue} onValueChange={handleValueChange} disabled={disabled}>
            <SelectTrigger
                ref={triggerRef}
                id={id}
                className={cn("min-w-[130px]", showTriggerLabel && "gap-2 px-3", className)}
                data-testid={triggerTestId}
                title={selectedLabel}
                aria-label={resolvedTriggerAriaLabel}
                aria-labelledby={ariaLabelledby}
                aria-describedby={ariaDescribedby}
                aria-invalid={ariaInvalid}
                aria-required={ariaRequired}
            >
                {showTriggerLabel ? <span aria-hidden="true" className="shrink-0 text-xs font-medium text-muted-foreground">{triggerAriaLabel}</span> : null}
                <SelectValue placeholder={resolvedPlaceholder}>{selectedOption?.triggerLabel}</SelectValue>
            </SelectTrigger>
            <SelectContent data-testid={contentTestId}>
                {allOptions.map((option) => (
                    <SelectItem
                        key={option.value}
                        value={option.value}
                        disabled={option.disabled}
                        data-testid={optionTestIdForValue(option.value)}
                    >
                        {option.label}
                    </SelectItem>
                ))}
            </SelectContent>
        </Select>
    )
}
