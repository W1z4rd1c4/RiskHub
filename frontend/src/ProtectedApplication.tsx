import { useEffect, useMemo } from 'react';
import { Route, Routes, useLocation } from 'react-router-dom';

import { MainLayout } from '@/components/layout';
import { MotionPreferences } from '@/components/ui/MotionPreferences';
import { LoadingState } from '@/components/ui/state';
import { useAuth } from '@/contexts/AuthContext';
import { DashboardFilterProvider } from '@/contexts/DashboardFilterContext';
import { PrincipalQueryBoundary } from '@/contexts/PrincipalQueryBoundary';
import { SHELL_NAMESPACES, type Namespace } from '@/i18n';
import { useTranslation } from '@/i18n/hooks';
import { RouteNamespaces } from '@/i18n/RouteNamespaces';
import {
    getRouteNamespaces,
    getRouteNamespacesForPathname,
} from '@/i18n/routeNamespaces';
import { protectedAppRoutes, type AppRouteDef } from '@/routing';

function renderRoute(route: AppRouteDef) {
    const routeNamespaces = getRouteNamespaces(route.key);
    const element = routeNamespaces.length > 0 ? (
        <RouteNamespaces key={route.key} namespaces={routeNamespaces}>
            {route.element}
        </RouteNamespaces>
    ) : route.element;

    return (
        <Route
            key={route.key}
            {...(route.index ? { index: true } : { path: route.path })}
            element={element}
        />
    );
}

export default function ProtectedApplication() {
    const location = useLocation();
    const { user } = useAuth();
    const { t, i18n } = useTranslation('common');
    const { ready } = useTranslation(SHELL_NAMESPACES);
    const routeNamespaces = useMemo(
        () => getRouteNamespacesForPathname(location.pathname, protectedAppRoutes),
        [location.pathname],
    );

    useEffect(() => {
        if (routeNamespaces.length > 0 && typeof i18n?.loadNamespaces === 'function') {
            void i18n.loadNamespaces(routeNamespaces as Namespace[]);
        }
    }, [i18n, routeNamespaces]);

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
