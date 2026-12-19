import i18n from '@/i18n';
import { toSafeT } from '@/i18n/hooks';

const ORPHAN_ENTITY_FALLBACK_KEYS: Readonly<Record<string, string>> = {
    asset: 'common:fallbacks.unknown_asset',
    control: 'common:fallbacks.unknown_control',
    department: 'common:fallbacks.unknown_department',
    item: 'common:fallbacks.unknown_item',
    kri: 'common:fallbacks.unknown_kri',
    process: 'common:fallbacks.unknown_process',
    risk: 'common:fallbacks.unknown_risk',
    threat: 'common:fallbacks.unknown_threat',
    user: 'common:fallbacks.unknown_user',
    vendor: 'common:fallbacks.unknown_vendor',
};

type OrphanLabelTranslator = (key: string, options?: Record<string, unknown>) => string;

const defaultTranslate: OrphanLabelTranslator = (key, options) => toSafeT(i18n.t)(key, options);

export function buildOrphanResolutionLabel(
    value: string | null | undefined,
    entityName: string,
    translate: OrphanLabelTranslator = defaultTranslate,
): string {
    const trimmed = value?.trim();
    if (trimmed) {
        return trimmed;
    }
    const fallbackKey = ORPHAN_ENTITY_FALLBACK_KEYS[entityName];
    if (fallbackKey) {
        return translate(fallbackKey);
    }
    return translate('common:fallbacks.unknown_named', { entity: entityName });
}

export function resolveOrphanStaleTarget({ stale }: { stale: boolean }) {
    return {
        canSubmit: !stale,
        errorKey: stale ? 'orphaned_items.errors.stale_target' : null,
    };
}
