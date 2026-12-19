import { useEffect, useLayoutEffect, useRef, useState } from 'react';

import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { useDebouncedValue } from '@/hooks/useDebouncedValue';
import { useTranslation } from '@/i18n/hooks';

export interface RemoteLookupOption {
    id: number;
    label: string;
    secondary_label?: string | null;
    disabled?: boolean;
}

export interface RemoteMultiFilterProps {
    emptyLabel: string;
    filterKey: string;
    label: string;
    loadOptions: (params: { search?: string; selectedIds: number[] }) => Promise<RemoteLookupOption[]>;
    lookupKey: string;
    onChange: (value: number[]) => void;
    searchAriaLabel: string;
    searchPlaceholder: string;
    selectedIds: number[];
    testIdPrefix: string;
}

export function RemoteMultiFilter({
    emptyLabel,
    filterKey,
    label,
    loadOptions,
    lookupKey,
    onChange,
    searchAriaLabel,
    searchPlaceholder,
    selectedIds,
    testIdPrefix,
}: RemoteMultiFilterProps) {
    const { t } = useTranslation('common');
    const [search, setSearch] = useState('');
    const debouncedSearch = useDebouncedValue(search, 250);
    // URL parsing recreates arrays; preserve order while comparing selected IDs by value.
    const selectedIdsKey = selectedIds.join(',');
    const [options, setOptions] = useState<RemoteLookupOption[]>([]);
    const [isLoading, setIsLoading] = useState(false);
    const [hasError, setHasError] = useState(false);
    const [retryAttempt, setRetryAttempt] = useState(0);
    const loadOptionsRef = useRef(loadOptions);

    useLayoutEffect(() => {
        loadOptionsRef.current = loadOptions;
    }, [loadOptions]);

    useEffect(() => {
        if (!lookupKey) return;
        let active = true;
        setIsLoading(true);
        setHasError(false);
        void loadOptionsRef.current({
            search: debouncedSearch.trim() || undefined,
            selectedIds: selectedIdsKey ? selectedIdsKey.split(',').map(Number) : [],
        }).then((result) => {
            if (!active) return;
            setOptions(result);
            setHasError(false);
        }).catch(() => {
            if (!active) return;
            setOptions([]);
            setHasError(true);
        }).finally(() => {
            if (active) setIsLoading(false);
        });
        return () => { active = false; };
    }, [debouncedSearch, lookupKey, retryAttempt, selectedIdsKey]);

    return (
        <fieldset className="space-y-2" data-testid={`${testIdPrefix}-filter-control-${filterKey}`}>
            <legend className="text-xs font-bold text-foreground">{label}</legend>
            <Input
                type="search"
                size="compact"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder={searchPlaceholder}
                aria-label={searchAriaLabel}
                data-testid={`${testIdPrefix}-filter-${filterKey}-search`}
            />
            <div className="max-h-36 space-y-1 overflow-y-auto rounded-lg border border-border p-2" aria-busy={isLoading}>
                {options.map((option) => {
                    const checked = selectedIds.includes(option.id);
                    return (
                        <label key={option.id} className="flex items-start gap-2 rounded p-1.5 text-xs text-foreground hover:bg-tint/5">
                            <Checkbox
                                value={option.id}
                                checked={checked}
                                disabled={option.disabled && !checked}
                                data-testid={`${testIdPrefix}-filter-${filterKey}-option-${option.id}`}
                                onChange={() => onChange(
                                    checked
                                        ? selectedIds.filter((id) => id !== option.id)
                                        : [...selectedIds, option.id],
                                )}
                                className="mt-0.5"
                            />
                            <span className="min-w-0">
                                <span className="block truncate">{option.label}</span>
                                {option.secondary_label ? (
                                    <span className="block truncate text-muted-foreground">{option.secondary_label}</span>
                                ) : null}
                            </span>
                        </label>
                    );
                })}
                {!isLoading && hasError ? (
                    <div role="alert" className="flex items-center justify-between gap-2 p-1.5 text-xs text-destructive">
                        <span>{t('errors.load_failed')}</span>
                        <Button
                            type="button"
                            variant="outline"
                            size="compact"
                            onClick={() => setRetryAttempt((current) => current + 1)}
                        >
                            {t('actions.retry')}
                        </Button>
                    </div>
                ) : null}
                {!isLoading && !hasError && options.length === 0 ? (
                    <p className="p-1.5 text-xs text-muted-foreground">{emptyLabel}</p>
                ) : null}
            </div>
        </fieldset>
    );
}
