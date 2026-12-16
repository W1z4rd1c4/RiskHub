import { Children, useId, useState, type ReactNode } from 'react';
import { ChevronDown, ChevronUp, Filter, RefreshCw, Search, X } from 'lucide-react';

import { useTranslation } from '@/i18n/hooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { NativeSelect } from '@/components/ui/native-select';
import { Card } from '@/components/ui/card';

interface RegisterFilterOption {
    value: string;
    label: string;
}

export interface RegisterFilterChip {
    key: string;
    label: string;
}

interface RegisterListToolbarProps {
    activeFilterCount: number;
    availableFilters: RegisterFilterOption[];
    chips: RegisterFilterChip[];
    children?: ReactNode;
    clearAllLabel: string;
    filterCountLabel: string;
    filtersLabel: string;
    isLoading: boolean;
    lifecycleControl: ReactNode;
    onAddFilter: (key: string) => void;
    onClearAll: () => void;
    onRefresh: () => void;
    onRemoveFilter: (key: string) => void;
    removeFilterLabel: (chipLabel: string) => string;
    onSearchChange: (value: string) => void;
    refreshLabel: string;
    search: string;
    searchPlaceholder: string;
    testIdPrefix: string;
}

export function RegisterListToolbar({
    activeFilterCount,
    availableFilters,
    chips,
    children,
    clearAllLabel,
    filterCountLabel,
    filtersLabel,
    isLoading,
    lifecycleControl,
    onAddFilter,
    onClearAll,
    onRefresh,
    onRemoveFilter,
    onSearchChange,
    refreshLabel,
    removeFilterLabel,
    search,
    searchPlaceholder,
    testIdPrefix,
}: RegisterListToolbarProps) {
    const { t } = useTranslation('common');
    const [expanded, setExpanded] = useState(true);
    const filtersId = useId();
    const hasFields = Children.toArray(children).length > 0;
    const toggleLabel = expanded ? t('filters.collapse') : t('filters.expand');

    return (
        <Card as="section" padding="compact" className="@container space-y-3" aria-label={filtersLabel}>
            <div className="flex flex-wrap items-start gap-2">
                <label className="relative block min-w-48 max-w-full flex-auto">
                    {/* The accessible label sizes the field for its localized hint, icon and clear button.
                        Wrap the controls when needed and keep the field stable while typing. */}
                    <span className="block h-0 overflow-hidden pl-10 pr-8 text-sm whitespace-nowrap">
                        {searchPlaceholder}
                    </span>
                    <Search className="pointer-events-none absolute left-3 top-1/2 z-10 h-4 w-4 -translate-y-1/2 text-icon-muted" aria-hidden="true" />
                    <Input
                        data-testid={`${testIdPrefix}-search-input`}
                        type="search"
                        placeholder={searchPlaceholder}
                        value={search}
                        onChange={(event) => onSearchChange(event.target.value)}
                        className="pl-10"
                    />
                </label>
                <div className="flex max-w-full flex-wrap items-start gap-2 [&_[role=combobox]]:w-auto">
                    {lifecycleControl}
                    <label className="glass relative flex h-10 items-center gap-2 rounded-lg px-3 text-sm text-foreground focus-within:outline-hidden focus-within:ring-1 focus-within:ring-ring">
                        <Filter className="h-4 w-4" aria-hidden="true" />
                        <span>{filtersLabel}</span>
                        {activeFilterCount > 0 ? (
                            <Badge tone="accent" srLabel={filterCountLabel}>
                                {activeFilterCount}
                            </Badge>
                        ) : null}
                        <NativeSelect
                            overlay
                            data-testid={`${testIdPrefix}-add-filter`}
                            aria-label={filtersLabel}
                            value=""
                            onChange={(event) => {
                                if (event.target.value) {
                                    setExpanded(true);
                                    onAddFilter(event.target.value);
                                }
                            }}
                        >
                            <option value="">{filtersLabel}</option>
                            {availableFilters.map((option) => (
                                <option key={option.value} value={option.value}>{option.label}</option>
                            ))}
                        </NativeSelect>
                    </label>
                    {hasFields ? (
                        <Button
                            variant="secondary"
                            size="icon"
                            aria-label={toggleLabel}
                            title={toggleLabel}
                            aria-expanded={expanded}
                            aria-controls={filtersId}
                            onClick={() => setExpanded(!expanded)}
                        >
                            {expanded ? <ChevronUp aria-hidden="true" /> : <ChevronDown aria-hidden="true" />}
                        </Button>
                    ) : null}
                    <Button
                        variant="secondary"
                        size="icon"
                        onClick={onRefresh}
                        data-testid={`${testIdPrefix}-refresh-button`}
                        aria-label={refreshLabel}
                        title={refreshLabel}
                        isLoading={isLoading}
                    >
                        {!isLoading ? <RefreshCw aria-hidden="true" /> : null}
                    </Button>
                </div>
            </div>

            {hasFields ? (
                <div id={filtersId} hidden={!expanded}>
                    <div className="grid items-start gap-2 @lg:grid-cols-2 @xl:grid-cols-3 @3xl:grid-cols-4">
                        {children}
                    </div>
                </div>
            ) : null}

            {chips.length > 0 ? (
                <div className="flex flex-wrap items-center gap-2" aria-live="polite">
                    {chips.map((chip) => (
                        <span key={chip.key} data-testid={`${testIdPrefix}-filter-chip-${chip.key}`} className="inline-flex items-center gap-1 rounded-full border border-accent/25 bg-accent/10 py-1 pl-3 pr-1 text-xs text-accent-text">
                            {chip.label}
                            <Button
                                variant="secondary"
                                size="iconCompact"
                                onClick={() => onRemoveFilter(chip.key)}
                                aria-label={removeFilterLabel(chip.label)}
                                className="rounded-full"
                            >
                                <X className="h-3 w-3" aria-hidden="true" />
                            </Button>
                        </span>
                    ))}
                    <Button variant="secondary" size="compact" data-testid={`${testIdPrefix}-clear-filters`} onClick={onClearAll}>
                        {clearAllLabel}
                    </Button>
                </div>
            ) : null}
        </Card>
    );
}
