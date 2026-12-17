import { lazy, Suspense, type ReactNode } from 'react';
import {
  Navigate,
  Route,
  RouterProvider,
  Routes,
  createBrowserRouter,
  useLocation,
} from 'react-router-dom';
import { INITIAL_NAMESPACES } from '@/i18n';
import { useTranslation } from '@/i18n/hooks';
import { AuthProvider, useAuth } from '@/contexts/AuthContext';
import { ThemeProvider } from '@/contexts/ThemeContext';
import { LanguageProvider } from '@/contexts/LanguageContext';
import { FeedbackProvider } from '@/contexts/FeedbackContext';
import { ErrorBoundary } from '@/components/ErrorBoundary';
import { publicRoutes } from '@/routing/public';
import type { AppRouteDef } from '@/routing/types';
import { LoadingState } from '@/components/ui/state';

const ProtectedApplication = lazy(() => import('@/ProtectedApplication'));

export function ProtectedRoute({ children }: { children: React.ReactNode }) {
  const { isAuthenticated, isLoading, bootstrapStatus } = useAuth();
  const { t } = useTranslation('common');
  const location = useLocation();
  const returnTo = `${location.pathname}${location.search}${location.hash}`;

  if (isLoading) {
    return <LoadingState layout="page" label={t('loading.generic')} className="min-h-screen" />;
  }
  if (!isAuthenticated && bootstrapStatus === 'error') {
    const qs = new URLSearchParams({ returnTo, authError: 'service_unavailable' }).toString();
    return <Navigate to={`/login?${qs}`} replace />;
  }
  if (!isAuthenticated) {
    const qs = new URLSearchParams({ returnTo }).toString();
    return <Navigate to={`/login?${qs}`} replace />;
  }

  return <>{children}</>;
}

function RouteLoadingFallback() {
  const { t } = useTranslation('common');
  return <LoadingState layout="page" label={t('loading.generic')} className="min-h-screen" />;
}

function renderRoute(route: AppRouteDef) {
  return (
    <Route
      key={route.key}
      {...(route.index ? { index: true } : { path: route.path })}
      element={route.element}
    />
  );
}

function AppRoutes() {
  const location = useLocation();
  const resetKey = `${location.pathname}${location.search}${location.hash}`;

  return (
    <ErrorBoundary resetKey={resetKey}>
      <Suspense fallback={<RouteLoadingFallback />}>
        <Routes>
          {publicRoutes.map(renderRoute)}

          <Route path="*" element={
            <ProtectedRoute>
              <ProtectedApplication />
            </ProtectedRoute>
          } />
        </Routes>
      </Suspense>
    </ErrorBoundary>
  );
}

const router = createBrowserRouter([
  {
    path: '*',
    element: <RouteScope><AppRoutes /></RouteScope>,
  },
]);

function App() {
  return (
    <AuthProvider>
      <RouterProvider router={router} />
    </AuthProvider>
  );
}

/** Public authentication screens survive their own principal transition so login
 * redirects and display-once results complete. Protected data stays inside
 * `ProtectedApplication`'s `PrincipalQueryBoundary` and is disposed on logout
 * or principal change. `FeedbackProvider` (toasts, D9) wraps every route so a
 * toast outlives the navigation it precedes. */
export function RouteScope({ children }: { children: ReactNode }) {
  const { ready } = useTranslation(INITIAL_NAMESPACES);
  return (
    <LanguageProvider>
      <ThemeProvider>
        {ready === false ? (
          <div className="min-h-screen bg-background" aria-busy="true" />
        ) : (
          <FeedbackProvider>{children}</FeedbackProvider>
        )}
      </ThemeProvider>
    </LanguageProvider>
  );
}

export default App;
