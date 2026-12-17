import { Route, Routes } from 'react-router-dom';

import { MainLayout } from '@/components/layout';
import { MotionPreferences } from '@/components/ui/MotionPreferences';
import { LoadingState } from '@/components/ui/state';
import { useAuth } from '@/contexts/AuthContext';
import { DashboardFilterProvider } from '@/contexts/DashboardFilterContext';
import { PrincipalQueryBoundary } from '@/contexts/PrincipalQueryBoundary';
import { PROTECTED_NAMESPACES } from '@/i18n';
import { useTranslation } from '@/i18n/hooks';
import { protectedAppRoutes, type AppRouteDef } from '@/routing';

function renderRoute(route: AppRouteDef) {
    return (
        <Route
            key={route.key}
            {...(route.index ? { index: true } : { path: route.path })}
            element={route.element}
        />
    );
}

export default function ProtectedApplication() {
    const { user } = useAuth();
    const { t } = useTranslation('common');
    const { ready } = useTranslation(PROTECTED_NAMESPACES);

    return (
        <PrincipalQueryBoundary principalId={user?.id ?? null}>
            <MotionPreferences>
                {ready === false ? (
                    <LoadingState layout="page" label={t('loading.generic')} className="min-h-screen" />
                ) : (
                    <Routes>
                        <Route
                            path="/"
                            element={(
                                <DashboardFilterProvider>
                                    <MainLayout />
                                </DashboardFilterProvider>
                            )}
                        >
                            {protectedAppRoutes.map(renderRoute)}
                        </Route>
                    </Routes>
                )}
            </MotionPreferences>
        </PrincipalQueryBoundary>
    );
}
