import { useId } from 'react';

import { SegmentedControl } from '@/components/ui/segmented-control';
import type { SupportedLanguage } from '@/i18n';
import { cn } from '@/lib/utils';

/** Display order of the segmented pair; the codes are also the visible button text. */
const LANGUAGES: readonly SupportedLanguage[] = ['cs', 'en'];

export interface LanguageSwitchProps {
    value: SupportedLanguage;
    onChange: (language: SupportedLanguage) => void;
    /** Translated name of the control ("Language"); names the button group. */
    label: string;
    /** Also show `label` as text before the pair (hidden below `sm`). */
    showLabel?: boolean;
    disabled?: boolean;
    className?: string;
}

/**
 * CS / EN language switch for public and pre-auth pages (audit 2026-09-30 §4.20,
 * DS-24 / GAP-C-22): one pattern, the shared `aria-pressed` `SegmentedControl` pair in a
 * named group (#187). The caller owns the language change (`onChange`) so each page keeps
 * its own activation and error handling; colours come from theme tokens only.
 */
export function LanguageSwitch({ value, onChange, label, showLabel = false, disabled = false, className }: LanguageSwitchProps) {
    const labelId = useId();
    return (
        <div className={cn('flex items-center gap-3', className)}>
            {showLabel ? (
                <span id={labelId} className="hidden text-xs font-medium uppercase tracking-widest text-muted-foreground sm:inline">
                    {label}
                </span>
            ) : null}
            {/* #187: the shared segmented control; it reports every choice, even the
                pressed language, which supersedes a still-loading switch to the other one. */}
            <SegmentedControl
                {...(showLabel ? { 'aria-labelledby': labelId } : { 'aria-label': label })}
                options={LANGUAGES.map((language) => ({ value: language, label: language.toUpperCase() }))}
                value={value}
                onValueChange={onChange}
                disabled={disabled}
            />
        </div>
    );
}
