import type { SelectOption } from '@/components/ui/ThemedSelect';

export type LinkSearchState = 'loading' | 'error' | 'ready';

/** An old page can remain in the cache while the next search is debounced or refetched. */
export function linkSearchState(
    search: string,
    debounced: string,
    query: { isPending: boolean; isError: boolean; isPlaceholderData: boolean },
): LinkSearchState {
    if (search !== debounced || query.isPending || query.isPlaceholderData) return 'loading';
    return query.isError ? 'error' : 'ready';
}

/** Recheck membership for both the link button and any open confirmation. */
export function selectedLinkTarget(state: LinkSearchState, options: SelectOption[], value: string) {
    if (state !== 'ready' || !value) return undefined;
    return options.find((option) => option.value === value && !option.disabled);
}
