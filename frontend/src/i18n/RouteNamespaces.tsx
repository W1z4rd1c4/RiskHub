import { Suspense, type ReactNode } from 'react';

import { LoadingState } from '@/components/ui/state';
import type { Namespace } from '@/i18n';
import { useTranslation } from '@/i18n/hooks';

interface RouteNamespacesProps {
    namespaces: readonly Namespace[];
    fallback?: ReactNode;
    children: ReactNode;
}

/**
 * Loads route-scoped i18n namespaces before rendering children so `useSuspense: false`
 * never flashes untranslated keys while a domain locale chunk is in flight.
 * Wrapping ready children in a local Suspense boundary ensures lazy route chunks do not
 * hide a previously committed fallback behind an ancestor Suspense boundary (avoiding
 * duplicate hidden `Loading...` status elements in `<main>`).
 */
export function RouteNamespaces({ namespaces, fallback, children }: RouteNamespacesProps) {
    const { t } = useTranslation('common');
    const { ready } = useTranslation(namespaces.length > 0 ? namespaces : 'common');
    const loadingFallback = fallback !== undefined
        ? <>{fallback}</>
        : <LoadingState layout="page" label={t('loading.generic')} />;

    if (namespaces.length > 0 && ready === false) {
        return loadingFallback;
    }

    return <Suspense fallback={loadingFallback}>{children}</Suspense>;
}
