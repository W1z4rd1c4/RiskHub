/** Normalize lookup text only. Keep original values for display, identity and writes. */
export function searchText(value: string | null | undefined): string {
    return (value ?? '').trim().normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();
}
