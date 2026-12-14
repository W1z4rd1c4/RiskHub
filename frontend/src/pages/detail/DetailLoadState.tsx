import { BackButton } from '@/components/ui/BackButton';
import { ErrorState } from '@/components/ui/state';
import { usePageTitle } from '@/hooks/usePageTitle';
import { useTranslation } from '@/i18n/hooks';

interface DetailLoadUnavailableStateProps {
    backLabel: string;
    isRetrying?: boolean;
    onBack: () => void;
    onRetry?: () => void;
}

interface DetailStaleWarningProps {
    isRetrying?: boolean;
    onRetry: () => void;
}

export function DetailLoadUnavailableState({
    backLabel,
    isRetrying = false,
    onBack,
    onRetry,
}: DetailLoadUnavailableStateProps) {
    const { t } = useTranslation('common');
    // D7 / NAV-01: this state replaces the whole detail route, so it carries
    // the route's `h1` (focused by the layout after navigation) and title.
    usePageTitle(t('detail_load.unavailable_title'));

    // #191: the shared page-level ErrorState (one `role="alert"`, no card of its own, like the
    // page LoadingState it replaces); Retry stays focusable while a retry is in flight.
    return (
        <ErrorState
            layout="page"
            headingLevel={1}
            title={t('detail_load.unavailable_title')}
            message={t('detail_load.unavailable_description')}
            onRetry={onRetry}
            isRetrying={isRetrying}
            actions={<BackButton label={backLabel} onClick={onBack} />}
            testId="detail-load-unavailable"
        />
    );
}

export function DetailStaleWarning({ isRetrying = false, onRetry }: DetailStaleWarningProps) {
    const { t } = useTranslation('common');

    // §4.15: a refetch error over stale data is the shared ErrorState banner.
    return (
        <ErrorState
            variant="banner"
            title={t('detail_load.stale_title')}
            message={t('detail_load.stale_description')}
            onRetry={onRetry}
            isRetrying={isRetrying}
        />
    );
}
