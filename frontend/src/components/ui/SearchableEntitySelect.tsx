import { useRef, type AriaAttributes, type Ref } from 'react';
import { Search } from 'lucide-react';

import { Button } from '@/components/ui/button';
import type { LinkSearchState } from '@/lib/linkLookup';
import { Input } from '@/components/ui/input';
import { ThemedSelect, type SelectOption } from '@/components/ui/ThemedSelect';
import { useTranslation } from '@/i18n/hooks';

export interface SearchableEntitySelectProps {
    value: string;
    onValueChange: (value: string) => void;
    options: SelectOption[];
    placeholder?: string;
    /** Raw (undebounced) search text; the owner debounces and refetches server-side. */
    searchValue: string;
    onSearchChange: (value: string) => void;
    searchPlaceholder?: string;
    /** A new link is a draft. Editing its search invalidates the pick immediately.
     * Owner edit fields omit this prop and retain their existing assignment. */
    linkSearch?: LinkSearchState;
    triggerTestId?: string;
    disabled?: boolean;
    triggerRef?: Ref<HTMLButtonElement>;
    id?: string;
    'aria-labelledby'?: string;
    'aria-describedby'?: string;
    'aria-invalid'?: AriaAttributes['aria-invalid'];
    'aria-required'?: AriaAttributes['aria-required'];
}

/**
 * A link-picker select with a server-driven search box (the KRI-form lookup
 * precedent): typing narrows the option query via the list endpoint's
 * `search` param, so the picker is never capped at the first page of rows.
 * The empty search keeps a sane initial page.
 */
export function SearchableEntitySelect({
    value,
    onValueChange,
    options,
    placeholder,
    searchValue,
    onSearchChange,
    searchPlaceholder,
    linkSearch,
    triggerTestId,
    disabled = false,
    triggerRef,
    id,
    'aria-labelledby': ariaLabelledby,
    'aria-describedby': ariaDescribedby,
    'aria-invalid': ariaInvalid,
    'aria-required': ariaRequired,
}: SearchableEntitySelectProps) {
    const { t } = useTranslation('common');
    const searchRef = useRef<HTMLInputElement>(null);
    const selection = linkSearch && options.find((option) => option.value === value);
    const status = !linkSearch ? null : linkSearch === 'loading' ? t('labels.loading')
        : linkSearch === 'error' ? t('errors.load_failed')
        : options.length === 0 ? t('labels.no_results') : null;
    return (
        <div className="space-y-2">
            <Input
                ref={searchRef}
                type="text"
                size="compact"
                leadingIcon={Search}
                disabled={disabled}
                value={searchValue}
                onChange={(event) => {
                    if (linkSearch && value) onValueChange('');
                    onSearchChange(event.target.value);
                }}
                placeholder={searchPlaceholder ?? t('filters.search_items')}
                aria-label={searchPlaceholder ?? t('filters.search_items')}
                data-testid={triggerTestId ? `${triggerTestId}-search` : undefined}
            />
            <ThemedSelect
                id={id}
                value={linkSearch && !selection ? '' : value}
                onValueChange={onValueChange}
                options={options}
                placeholder={placeholder}
                disabled={disabled || Boolean(status)}
                triggerTestId={triggerTestId}
                triggerRef={triggerRef}
                aria-labelledby={ariaLabelledby}
                aria-describedby={ariaDescribedby}
                aria-invalid={ariaInvalid}
                aria-required={ariaRequired}
            />
            {linkSearch && (
                <div role="status" className="text-xs text-muted-foreground empty:hidden">
                    {status}
                </div>
            )}
            {linkSearch && value && (
                <Button
                    type="button"
                    variant="ghost"
                    size="compact"
                    disabled={disabled}
                    aria-label={selection ? t('actions.clear_selection_named', { name: selection.label }) : t('actions.clear')}
                    onClick={() => {
                        onValueChange('');
                        onSearchChange('');
                        searchRef.current?.focus();
                    }}
                >
                    {t('actions.clear')}
                </Button>
            )}
        </div>
    );
}
