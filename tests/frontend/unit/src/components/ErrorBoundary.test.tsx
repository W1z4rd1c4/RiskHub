import type { ReactElement, ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import { Outlet } from 'react-router-dom';

type RouteDef = {
    key: string;
    path?: string;
    index?: boolean;
    element: ReactElement;
};

function ThrowingChild(): never {
    throw new Error('route crashed');
}

function HealthyChild() {
    return <div>Healthy route</div>;
}

async function renderAppAt(
    path: string,
    routes: {
        publicRoutes?: RouteDef[];
        protectedAppRoutes?: RouteDef[];
    },
) {
    window.history.pushState({}, '', path);
    vi.resetModules();
    vi.doMock('@/contexts/AuthContext', () => ({
        AuthProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
        useAuth: () => ({
            isAuthenticated: true,
            isLoading: false,
            isPreferencesHydrated: true,
            bootstrapStatus: 'ready',
        }),
    }));
    vi.doMock('@/contexts/ThemeContext', () => ({
        ThemeProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
    }));
    vi.doMock('@/contexts/DashboardFilterContext', () => ({
        DashboardFilterProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
    }));
    vi.doMock('@/components/layout', () => ({
        MainLayout: () => (
            <main data-testid="app-layout">
                <Outlet />
            </main>
        ),
    }));
    vi.doMock('@/i18n/hooks', () => ({
        useTranslation: () => ({
            t: (key: string) => key,
        }),
    }));
    vi.doMock('@/routing/public', () => ({
        resolvePublicRoute: () => undefined,
        publicRoutes: routes.publicRoutes ?? [],
    }));
    vi.doMock('@/routing', () => ({
        protectedAppRoutes: routes.protectedAppRoutes ?? [],
    }));

    const { default: App } = await import('@/App');
    return render(<App />);
}

describe('ErrorBoundary', () => {
    afterEach(() => {
        vi.restoreAllMocks();
        vi.resetModules();
        window.history.pushState({}, '', '/');
    });

    it('renders_fallback_when_child_route_throws', async () => {
        vi.spyOn(console, 'error').mockImplementation(() => undefined);
        const { ErrorBoundary } = await import('@/components/ErrorBoundary');

        render(
            <ErrorBoundary resetKey="stable">
                <ThrowingChild />
            </ErrorBoundary>,
        );

        expect(await screen.findByRole('alert')).toHaveTextContent(/something went wrong/i);
        expect(screen.getByRole('button', { name: /retry/i })).toBeInTheDocument();
    });

    it('logs_caught_render_error_and_component_stack_via_logger', async () => {
        const logErrorMock = vi.fn();
        vi.spyOn(console, 'error').mockImplementation(() => undefined);
        vi.resetModules();
        vi.doMock('@/services/logger', () => ({
            logError: logErrorMock,
        }));
        const { ErrorBoundary } = await import('@/components/ErrorBoundary');

        render(
            <ErrorBoundary resetKey="telemetry">
                <ThrowingChild />
            </ErrorBoundary>,
        );

        expect(await screen.findByRole('alert')).toBeInTheDocument();
        expect(logErrorMock).toHaveBeenCalledWith(
            'ErrorBoundary caught render error',
            expect.objectContaining({
                error: expect.objectContaining({ message: 'route crashed' }) as Error,
                componentStack: expect.stringContaining('ThrowingChild') as string,
            }),
        );
    });

    it('renders_fallback_when_public_route_throws', async () => {
        vi.spyOn(console, 'error').mockImplementation(() => undefined);

        await renderAppAt('/login', {
            publicRoutes: [{ key: 'login', path: 'login', element: <ThrowingChild /> }],
        });

        expect(await screen.findByRole('alert')).toHaveTextContent(/something went wrong/i);
        expect(screen.getByRole('button', { name: /retry/i })).toBeInTheDocument();
    });

    it('renders_fallback_when_protected_child_route_throws', async () => {
        vi.spyOn(console, 'error').mockImplementation(() => undefined);

        await renderAppAt('/controls', {
            protectedAppRoutes: [{ key: 'controls', path: 'controls', element: <ThrowingChild /> }],
        });

        expect(await screen.findByRole('alert')).toHaveTextContent(/something went wrong/i);
        expect(screen.getByRole('button', { name: /retry/i })).toBeInTheDocument();
    });

    it('resets_error_on_location_change', async () => {
        vi.spyOn(console, 'error').mockImplementation(() => undefined);

        await renderAppAt('/broken', {
            publicRoutes: [
                { key: 'broken', path: 'broken', element: <ThrowingChild /> },
                { key: 'healthy', path: 'healthy', element: <HealthyChild /> },
            ],
        });

        expect(screen.getByRole('alert')).toHaveTextContent(/something went wrong/i);

        act(() => {
            window.history.pushState({}, '', '/healthy');
            window.dispatchEvent(new PopStateEvent('popstate'));
        });

        expect(await screen.findByText('Healthy route')).toBeInTheDocument();
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });
});
