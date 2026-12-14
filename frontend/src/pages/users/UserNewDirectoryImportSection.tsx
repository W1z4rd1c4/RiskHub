import { Building2 } from 'lucide-react';

import { InlineMessage } from '@/components/ui/inline-message';
import { DirectoryUserImportPanel } from '@/components/users/DirectoryUserImportPanel';
import { useTranslation } from '@/i18n/hooks';
import type { AuthConfigResponse } from '@/services/authApi';
import type { DirectoryImportResponse } from '@/types/directory';
import { Card } from '@/components/ui/card';

interface UserNewDirectoryImportSectionProps {
    authConfig: AuthConfigResponse | null;
    isDirectoryProviderUnavailable: boolean;
    onImported: (result: DirectoryImportResponse) => void;
    onProviderUnavailableChange: (isUnavailable: boolean) => void;
}

export function UserNewDirectoryImportSection({
    authConfig,
    isDirectoryProviderUnavailable,
    onImported,
    onProviderUnavailableChange,
}: UserNewDirectoryImportSectionProps) {
    const { t } = useTranslation('admin');
    const showDirectorySetupHint = Boolean(authConfig?.sso_error) || isDirectoryProviderUnavailable;

    return (
        <Card className="space-y-4">
            <h2 className="text-lg font-semibold text-foreground flex items-center gap-2">
                <Building2 aria-hidden="true" className="h-5 w-5 text-accent-text" />
                {t('users.add_from_ad')}
            </h2>
            <p className="text-sm text-muted-foreground">
                {t('user_new.sso_import_help')}
            </p>
            {showDirectorySetupHint && (
                <InlineMessage tone="warning" title={t('user_new.directory_setup_hint_title')}>
                    <p>{t('user_new.directory_setup_hint_body')}</p>
                    {authConfig?.sso_error && (
                        <p className="mt-2 text-xs">{authConfig.sso_error}</p>
                    )}
                </InlineMessage>
            )}
            <DirectoryUserImportPanel
                onImported={onImported}
                onProviderUnavailableChange={onProviderUnavailableChange}
            />
        </Card>
    );
}
