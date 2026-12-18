import type { ReactNode } from 'react';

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
 */
export function RouteNamespaces({ namespaces, fallback, children }: RouteNamespacesProps) {
    const { t } = useTranslation('common');
    const { ready } = useTranslation(namespaces.length > 0 ? namespaces : 'common');

    if (namespaces.length > 0 && ready === false) {
        return fallback !== undefined
            ? <>{fallback}</>
            : <LoadingState layout="page" label={t('loading.generic')} />;
    }

    return <>{children}</>;
}
