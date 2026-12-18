import { lazy, Suspense } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { resolveCapabilityFlag } from '@/lib/capabilities';
import { User, Palette, Globe, BookOpen, Bell, Settings, Plug } from 'lucide-react';
import { PageContainer } from '@/components/layout/PageContainer';
import { PageHeader } from '@/components/layout/PageHeader';
import { useTranslation } from '@/i18n/hooks';
import { useAuth } from '@/contexts/AuthContext';
import { ProfileSettings, AppearanceSettings, LocalizationSettings, NotificationSettings } from '@/components/settings';
import { PluginDownload } from '@/components/settings/PluginDownload';
import { PluginReview } from '@/components/settings/PluginReview';
import { ConnectedApplications } from '@/components/settings/ConnectedApplications';
import { useContentTabQuery } from '@/hooks/useContentTabQuery';
import { Card } from '@/components/ui/card';
import { LoadingState } from '@/components/ui/state';
import { TabList, TabPanel } from '@/components/ui/tabs';

const DocumentationSettings = lazy(() =>
    import('@/components/settings/DocumentationSettings').then((module) => ({
        default: module.DocumentationSettings,
    })),
);

const settingsTabs = ['profile', 'appearance', 'localization', 'notifications', 'connections', 'documentation'] as const;
type TabId = (typeof settingsTabs)[number];
const TABS_ID_PREFIX = 'settings';

export function SettingsPage() {
    const { t } = useTranslation(['settings', 'auth', 'common']);
    const { user } = useAuth();
    const [params] = useSearchParams();
    const reviews = params.getAll('review');
    const downloads = params.getAll('download');
    const [activeTab, setActiveTab] = useContentTabQuery<TabId>({
        tabs: settingsTabs,
        defaultTab: 'profile',
    });

    const tabs = [
        { id: 'profile' as TabId, label: t('tabs.profile'), icon: User },
        { id: 'appearance' as TabId, label: t('tabs.appearance'), icon: Palette },
        { id: 'localization' as TabId, label: t('tabs.localization'), icon: Globe },
        { id: 'notifications' as TabId, label: t('tabs.notifications'), icon: Bell },
        { id: 'connections' as TabId, label: t('tabs.connections'), icon: Plug },
        { id: 'documentation' as TabId, label: t('tabs.documentation'), icon: BookOpen },
    ];

    return (
        <PageContainer>
            <PageHeader icon={Settings} title={t('title')} description={t('page_subtitle')} />

            {resolveCapabilityFlag(user?.me_capabilities?.identity, 'can_manage_own_credentials') && (
                <Link className="inline-flex rounded-lg border px-4 py-2 text-foreground underline" to="/auth/local/security">{t('auth:native.security_title')}</Link>
            )}

            <TabList
                tabs={tabs.map((tab) => ({ ...tab, testId: `settings-tab-${tab.id}` }))}
                activeTab={activeTab}
                onChange={setActiveTab}
                idPrefix={TABS_ID_PREFIX}
                ariaLabel={t('title')}
            />

            {settingsTabs.map((tab) => (
                <TabPanel key={tab} tab={tab} activeTab={activeTab} idPrefix={TABS_ID_PREFIX}>
                    {activeTab === tab ? (
                        <Card>
                            {tab === 'profile' && user ? <ProfileSettings user={user} nativeAccount={resolveCapabilityFlag(user.me_capabilities?.identity, 'can_manage_own_credentials')} /> : null}
                            {tab === 'appearance' ? <AppearanceSettings /> : null}
                            {tab === 'localization' ? <LocalizationSettings /> : null}
                            {tab === 'notifications' ? <NotificationSettings /> : null}
                            {tab === 'connections' && user && downloads.length > 0 && (
                                <PluginDownload account={user.id} reference={
                                    downloads.length === 1 && !reviews.length ? downloads[0] : ''
                                } />
                            )}
                            {tab === 'connections' && user && !downloads.length && (reviews.length > 0
                                ? <PluginReview account={user.id} plan={reviews.length === 1 ? reviews[0] : ''} />
                                : <ConnectedApplications account={user.id} />)}
                            {tab === 'documentation' ? (
                                <Suspense fallback={<LoadingState layout="section" label={t('common:loading.generic')} />}>
                                    <DocumentationSettings />
                                </Suspense>
                            ) : null}
                        </Card>
                    ) : null}
                </TabPanel>
            ))}
        </PageContainer>
    );
}

export default SettingsPage;
