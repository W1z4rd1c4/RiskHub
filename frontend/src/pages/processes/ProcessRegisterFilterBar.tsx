import { useEffect, useMemo, useState } from 'react';

import { RegisterFilterCard } from '@/components/ict-register/RegisterFilterCard';
import { RegisterListToolbar, type RegisterFilterChip } from '@/components/ict-register/RegisterListToolbar';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { NativeSelect } from '@/components/ui/native-select';
import { ThemedSelect } from '@/components/ui/ThemedSelect';
import { useDebouncedValue } from '@/hooks/useDebouncedValue';
import { useTranslation } from '@/i18n/hooks';
import { processApi } from '@/services/processApi';
import type { ProcessFacetOption, ProcessFacets, ProcessLookupOption } from '@/types/process';

import {
    PROCESS_REGISTER_CONFIG,
    type ProcessFilterKey,
    type ProcessLifecycleFilter,
    type ProcessRegisterFilterDefinition,
    type ProcessRegisterFilters,
} from './processRegisterConfig';

const FACET_KEYS: Partial<Record<ProcessFilterKey, keyof ProcessFacets>> = {
    l0_areas: 'l0',
    criticality: 'criticality',
    licensed_activity: 'licensed_activity',
    bcm_link: 'bcm_link',
    dr_test_result: 'dr_test_result',
};

function hasFilterValue(filters: ProcessRegisterFilters, key: ProcessFilterKey): boolean {
    const value = filters[key];
    if (Array.isArray(value)) return value.length > 0;
    if (typeof value === 'boolean') return true;
    if (value && typeof value === 'object') return value.min !== undefined || value.max !== undefined;
    return false;
}

function emptyValue(key: ProcessFilterKey): ProcessRegisterFilters[ProcessFilterKey] {
    if (key === 'cif' || key === 'is_complete') return null;
    if (key === 'mtpd') return {};
    return [];
}

interface RemoteMultiFilterProps {
    definition: ProcessRegisterFilterDefinition;
    label: string;
    onChange: (value: number[]) => void;
    selectedIds: number[];
    testIdPrefix: string;
}

function RemoteMultiFilter({ definition, label, onChange, selectedIds, testIdPrefix }: RemoteMultiFilterProps) {
    const { t } = useTranslation('processes');
    const [search, setSearch] = useState('');
    const debouncedSearch = useDebouncedValue(search, 250);
    // URL parsing recreates arrays; preserve order while comparing selected IDs by value.
    const selectedIdsKey = selectedIds.join(',');
    const [options, setOptions] = useState<ProcessLookupOption[]>([]);
    const [isLoading, setIsLoading] = useState(false);

    useEffect(() => {
        if (!definition.lookup) return;
        let active = true;
        setIsLoading(true);
        void processApi.getLookupOptions(definition.lookup, {
            search: debouncedSearch.trim() || undefined,
            selectedIds: selectedIdsKey ? selectedIdsKey.split(',').map(Number) : [],
        }).then((result) => {
            if (active) setOptions(result);
        }).catch(() => {
            if (active) setOptions([]);
        }).finally(() => {
            if (active) setIsLoading(false);
        });
        return () => { active = false; };
    }, [debouncedSearch, definition.lookup, selectedIdsKey]);

    return (
        <fieldset className="space-y-2" data-testid={`${testIdPrefix}-filter-control-${definition.key}`}>
            <legend className="text-xs font-bold text-foreground">{label}</legend>
            <Input
                type="search"
                size="compact"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder={t('register.filters.search_options')}
                aria-label={t('register.filters.search_options_for', { label })}
            />
            <div className="max-h-36 space-y-1 overflow-y-auto rounded-lg border border-border p-2" aria-busy={isLoading}>
                {options.map((option) => {
                    const checked = selectedIds.includes(option.id);
                    return (
                        <label key={option.id} className="flex items-start gap-2 rounded p-1.5 text-xs text-foreground hover:bg-tint/5">
                            <Checkbox value={option.id}
                                checked={checked}
                                disabled={option.disabled && !checked}
                                onChange={() => onChange(checked
                                    ? selectedIds.filter((id) => id !== option.id)
                                    : [...selectedIds, option.id])}
                                className="mt-0.5"
                            />
                            <span className="min-w-0">
                                <span className="block truncate">{option.label}</span>
                                {option.secondary_label ? <span className="block truncate text-muted-foreground">{option.secondary_label}</span> : null}
                            </span>
                        </label>
                    );
                })}
                {!isLoading && options.length === 0 ? <p className="p-1.5 text-xs text-muted-foreground">{t('register.filters.no_options')}</p> : null}
            </div>
        </fieldset>
    );
}

interface FacetMultiFilterProps {
    definition: ProcessRegisterFilterDefinition;
    label: string;
    onChange: (value: string[]) => void;
    options: ProcessFacetOption[];
    selected: string[];
    testIdPrefix: string;
}

function FacetMultiFilter({ definition, label, onChange, options, selected, testIdPrefix }: FacetMultiFilterProps) {
    return (
        <fieldset className="space-y-2" data-testid={`${testIdPrefix}-filter-control-${definition.key}`}>
            <legend className="text-xs font-bold text-foreground">{label}</legend>
            <div className="max-h-40 space-y-1 overflow-y-auto rounded-lg border border-border p-2">
                {options.map((option) => {
                    const checked = selected.includes(option.value);
                    return (
                        <label key={option.value} className="flex items-center justify-between gap-2 rounded p-1.5 text-xs text-foreground hover:bg-tint/5">
                            <span className="flex items-center gap-2">
                                <Checkbox value={option.value}
                                    checked={checked}
                                    disabled={option.disabled && !checked}
                                    onChange={() => onChange(checked
                                        ? selected.filter((value) => value !== option.value)
                                        : [...selected, option.value])}
                                />
                                {option.label}
                            </span>
                            <span className="tabular-nums text-muted-foreground">{option.count}</span>
                        </label>
                    );
                })}
            </div>
        </fieldset>
    );
}

interface ProcessRegisterFilterBarProps {
    facets: ProcessFacets;
    filters: ProcessRegisterFilters;
    isLoading: boolean;
    onClearAll: () => void;
    onFilterChange: <K extends keyof ProcessRegisterFilters>(key: K, value: ProcessRegisterFilters[K]) => void;
    onRefresh: () => void;
    onSearchChange: (value: string) => void;
    search: string;
}

export function ProcessRegisterFilterBar({
    facets,
    filters,
    isLoading,
    onClearAll,
    onFilterChange,
    onRefresh,
    onSearchChange,
    search,
}: ProcessRegisterFilterBarProps) {
    const { t } = useTranslation(['processes', 'common']);
    const selectedFromUrl = useMemo(
        () => PROCESS_REGISTER_CONFIG.filters.filter(({ key }) => hasFilterValue(filters, key)).map(({ key }) => key),
        [filters],
    );
    const [activeKeys, setActiveKeys] = useState<ProcessFilterKey[]>(selectedFromUrl);

    useEffect(() => {
        setActiveKeys((current) => [...new Set([...current, ...selectedFromUrl])]);
    }, [selectedFromUrl]);

    const labels = useMemo(() => Object.fromEntries(PROCESS_REGISTER_CONFIG.filters.map((definition) => [
        definition.key,
        t(definition.labelKey),
    ])) as Record<ProcessFilterKey, string>, [t]);

    const chips = useMemo<RegisterFilterChip[]>(() => [
        ...(filters.lifecycle !== 'active'
            ? [{ key: 'lifecycle', label: `${t('register.filters.lifecycle')}: ${t(`register.lifecycle.${filters.lifecycle}`)}` }]
            : []),
        ...PROCESS_REGISTER_CONFIG.filters
            .filter(({ key }) => hasFilterValue(filters, key))
            .map(({ key }) => ({ key, label: labels[key] })),
    ], [filters, labels, t]);

    const removeFilter = (key: string) => {
        if (key === 'lifecycle') {
            onFilterChange('lifecycle', 'active');
            return;
        }
        const typedKey = key as ProcessFilterKey;
        onFilterChange(typedKey, emptyValue(typedKey));
        setActiveKeys((current) => current.filter((candidate) => candidate !== typedKey));
    };

    const renderControl = (definition: ProcessRegisterFilterDefinition) => {
        const label = labels[definition.key];
        if (definition.kind === 'remote') {
            return (
                <RemoteMultiFilter
                    key={definition.key}
                    definition={definition}
                    label={label}
                    selectedIds={filters[definition.key] as number[]}
                    onChange={(value) => onFilterChange(definition.key, value)}
                    testIdPrefix="processes"
                />
            );
        }
        if (definition.kind === 'facet') {
            const localizeOption = (option: ProcessFacetOption): ProcessFacetOption => {
                const translationFields: Partial<Record<ProcessFilterKey, string>> = {
                    criticality: 'preliminary_criticality',
                    licensed_activity: 'licensed_activity',
                    bcm_link: 'bcm_link',
                    dr_test_result: 'dr_test_result',
                };
                const translationField = translationFields[definition.key];
                return translationField
                    ? { ...option, label: t(`values.${translationField}.${option.value}`, t('values.unknown')) }
                    : option;
            };
            return (
                <FacetMultiFilter
                    key={definition.key}
                    definition={definition}
                    label={label}
                    options={(facets[FACET_KEYS[definition.key] ?? 'l0'] ?? []).map(localizeOption)}
                    selected={filters[definition.key] as string[]}
                    onChange={(value) => onFilterChange(definition.key, value)}
                    testIdPrefix="processes"
                />
            );
        }
        if (definition.kind === 'boolean') {
            const current = filters[definition.key] as boolean | null;
            return (
                <label key={definition.key} className="space-y-2 text-xs font-bold text-foreground" data-testid={`processes-filter-control-${definition.key}`}>
                    <span>{label}</span>
                    <NativeSelect
                        size="compact"
                        value={current === null ? '' : String(current)}
                        onChange={(event) => onFilterChange(definition.key, event.target.value === '' ? null : event.target.value === 'true')}
                    >
                        <option value="">{t('register.boolean.any')}</option>
                        <option value="true">{t('register.boolean.yes')}</option>
                        <option value="false">{t('register.boolean.no')}</option>
                    </NativeSelect>
                </label>
            );
        }
        const range = filters.mtpd;
        return (
            <fieldset key={definition.key} className="space-y-2" data-testid="processes-filter-control-mtpd">
                <legend className="text-xs font-bold text-foreground">{label}</legend>
                <div className="flex gap-2">
                    <Input type="number" size="compact" min="0" value={range.min ?? ''} onChange={(event) => onFilterChange('mtpd', { ...range, min: event.target.value === '' ? undefined : Number(event.target.value) })} aria-label={t('register.filters.minimum', { label })} placeholder={t('register.filters.min')} />
                    <Input type="number" size="compact" min="0" value={range.max ?? ''} onChange={(event) => onFilterChange('mtpd', { ...range, max: event.target.value === '' ? undefined : Number(event.target.value) })} aria-label={t('register.filters.maximum', { label })} placeholder={t('register.filters.max')} />
                </div>
            </fieldset>
        );
    };

    return (
        <RegisterListToolbar
            activeFilterCount={chips.length}
            availableFilters={PROCESS_REGISTER_CONFIG.filters.filter(({ key }) => !activeKeys.includes(key)).map(({ key }) => ({ value: key, label: labels[key] }))}
            chips={chips}
            clearAllLabel={t('register.filters.clear_all')}
            filterCountLabel={t('register.filters.active_count', { count: chips.length })}
            filtersLabel={t('register.filters.add')}
            isLoading={isLoading}
            lifecycleControl={(
                <ThemedSelect
                    value={filters.lifecycle}
                    onValueChange={(value) => onFilterChange('lifecycle', value as ProcessLifecycleFilter)}
                    showTriggerLabel triggerAriaLabel={t('register.filters.lifecycle')}
                    triggerTestId="processes-status-filter-trigger"
                    contentTestId="processes-status-filter-content"
                    optionTestIdPrefix="processes-status-filter-option"
                    options={(() => {
                        const facetByValue = new Map((facets.lifecycle ?? []).map((option) => [option.value, option]));
                        return [
                            { value: 'active', label: t('register.lifecycle.active') },
                            { value: 'archived', label: t('register.lifecycle.archived') },
                            { value: 'all', label: t('register.lifecycle.all') },
                        ].map((option) => ({
                            ...option,
                            disabled: option.value === 'all'
                                ? false
                                : Boolean(facetByValue.get(option.value)?.disabled && filters.lifecycle !== option.value),
                        }));
                    })()}
                />
            )}
            onAddFilter={(key) => setActiveKeys((current) => [...new Set([...current, key as ProcessFilterKey])])}
            onClearAll={() => {
                setActiveKeys([]);
                onClearAll();
            }}
            onRefresh={onRefresh}
            onRemoveFilter={removeFilter}
            onSearchChange={onSearchChange}
            refreshLabel={t('common:actions.refresh')}
            removeFilterLabel={(label) => t('register.filters.remove', { label })}
            search={search}
            searchPlaceholder={t('filters.search_placeholder')}
            testIdPrefix="processes"
        >
            {activeKeys.map((key) => {
                const definition = PROCESS_REGISTER_CONFIG.filters.find((candidate) => candidate.key === key);
                if (!definition) return null;
                return (
                    <RegisterFilterCard key={key} removeLabel={t('common:filters.remove_control', { label: labels[key] })} onRemove={() => removeFilter(key)}>
                        {renderControl(definition)}
                    </RegisterFilterCard>
                );
            })}
        </RegisterListToolbar>
    );
}
