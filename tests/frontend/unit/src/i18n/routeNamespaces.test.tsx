import { readFileSync } from 'node:fs';
import path from 'node:path';
import { lazy, Suspense } from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import * as authzHook from '@/authz/useAuthz';
import { INITIAL_NAMESPACES, SHELL_NAMESPACES } from '@/i18n';
import * as i18nHooks from '@/i18n/hooks';
import { RouteNamespaces } from '@/i18n/RouteNamespaces';
import {
    getRouteNamespaces,
    getRouteNamespacesForPathname,
    INDEX_DASHBOARD_NAMESPACES,
    ROUTE_NAMESPACES,
} from '@/i18n/routeNamespaces';
import { protectedAppRoutes } from '@/routing';
import { RoleBasedIndex } from '@/routing/core';

const cwd = process.cwd();
const repoRoot = path.basename(cwd) === 'frontend' ? path.resolve(cwd, '..') : cwd;

describe('route i18n namespace splitting', () => {
    it('maps every protected route key explicitly and keeps admin out of shell and non-admin routes', () => {
        for (const route of protectedAppRoutes) {
            expect(ROUTE_NAMESPACES).toHaveProperty(route.key);
        }

        expect(SHELL_NAMESPACES).toEqual(['navigation', 'layout', 'notifications']);
        expect(SHELL_NAMESPACES).not.toContain('admin');
        expect(getRouteNamespaces('index')).toEqual([]);
        expect(INDEX_DASHBOARD_NAMESPACES).toEqual(['dashboard']);
        expect(getRouteNamespaces('risks')).toEqual(['risks']);
        expect(getRouteNamespaces('admin')).toEqual(['admin', 'settings']);
        expect(getRouteNamespaces('settings')).toEqual(['admin', 'settings']);
        expect(getRouteNamespaces('departments')).toEqual(['controls', 'dashboard', 'kris', 'risks']);
        expect(getRouteNamespacesForPathname('/', protectedAppRoutes)).toEqual([]);
        expect(getRouteNamespacesForPathname('/', protectedAppRoutes)).not.toContain('dashboard');
        expect(getRouteNamespacesForPathname('/departments', protectedAppRoutes)).toEqual(['controls', 'dashboard', 'kris', 'risks']);
        expect(getRouteNamespacesForPathname('/risks/42', protectedAppRoutes)).toContain('risks');
        expect(getRouteNamespacesForPathname('/risks/42', protectedAppRoutes)).not.toContain('admin');
        expect(getRouteNamespacesForPathname('/admin', protectedAppRoutes)).toEqual(['admin', 'settings']);
        expect(getRouteNamespacesForPathname('/settings', protectedAppRoutes)).toEqual(['admin', 'settings']);
    });

    it('covers every explicit ns:key namespace referenced in DepartmentsPage.tsx on /departments', () => {
        const departmentsPagePath = path.join(repoRoot, 'frontend', 'src', 'pages', 'DepartmentsPage.tsx');
        const source = readFileSync(departmentsPagePath, 'utf8');
        const referencedNamespaces = new Set<string>();
        const explicitNsKeyRe = /\bt\(\s*['"]([A-Za-z][\w-]*):[\w.-]+['"]/g;
        for (const match of source.matchAll(explicitNsKeyRe)) {
            if (match[1]) referencedNamespaces.add(match[1]);
        }

        expect(referencedNamespaces).toContain('controls');
        expect(referencedNamespaces).toContain('risks');
        expect(referencedNamespaces).toContain('dashboard');
        expect(referencedNamespaces).toContain('kris');

        const availableOnDepartments = new Set<string>([
            ...INITIAL_NAMESPACES,
            ...SHELL_NAMESPACES,
            ...ROUTE_NAMESPACES.departments,
        ]);
        const missing = [...referencedNamespaces].filter((ns) => !availableOnDepartments.has(ns));
        expect(missing).toEqual([]);
    });

    it('redirects Platform Admins on / to /admin before mounting the dashboard RouteNamespaces gate', () => {
        const requestedNamespaces: string[] = [];
        const useAuthzSpy = vi.spyOn(authzHook, 'useAuthz').mockReturnValue({
            canViewAdminConsole: true,
        } as ReturnType<typeof authzHook.useAuthz>);
        const useTranslationSpy = vi.spyOn(i18nHooks, 'useTranslation').mockImplementation(((ns?: unknown) => {
            if (Array.isArray(ns)) {
                for (const item of ns) {
                    if (typeof item === 'string') requestedNamespaces.push(item);
                }
            } else if (typeof ns === 'string') {
                requestedNamespaces.push(ns);
            }
            return {
                t: (key: string) => key,
                i18n: {} as never,
                ready: true,
            };
        }) as unknown as typeof i18nHooks.useTranslation);

        try {
            render(
                <MemoryRouter initialEntries={['/']}>
                    <Routes>
                        <Route index element={<RoleBasedIndex />} />
                        <Route path="/admin" element={<div>admin-console-destination</div>} />
                    </Routes>
                </MemoryRouter>,
            );

            expect(screen.getByText('admin-console-destination')).toBeInTheDocument();
            expect(requestedNamespaces).not.toContain('dashboard');
        } finally {
            useTranslationSpy.mockRestore();
            useAuthzSpy.mockRestore();
        }
    });

    it('mounts the dashboard RouteNamespaces gate on / for non-admin users', () => {
        const requestedNamespaces: string[] = [];
        const useAuthzSpy = vi.spyOn(authzHook, 'useAuthz').mockReturnValue({
            canViewAdminConsole: false,
        } as ReturnType<typeof authzHook.useAuthz>);
        const useTranslationSpy = vi.spyOn(i18nHooks, 'useTranslation').mockImplementation(((ns?: unknown) => {
            if (Array.isArray(ns)) {
                for (const item of ns) {
                    if (typeof item === 'string') requestedNamespaces.push(item);
                }
            } else if (typeof ns === 'string') {
                requestedNamespaces.push(ns);
            }
            return {
                t: (key: string) => key,
                i18n: {} as never,
                ready: false,
            };
        }) as unknown as typeof i18nHooks.useTranslation);

        try {
            render(
                <MemoryRouter initialEntries={['/']}>
                    <Routes>
                        <Route index element={<RoleBasedIndex />} />
                        <Route path="/admin" element={<div>admin-console-destination</div>} />
                    </Routes>
                </MemoryRouter>,
            );

            expect(screen.queryByText('admin-console-destination')).not.toBeInTheDocument();
            expect(screen.getByText('loading.generic')).toBeInTheDocument();
            expect(requestedNamespaces).toContain('dashboard');
        } finally {
            useTranslationSpy.mockRestore();
            useAuthzSpy.mockRestore();
        }
    });

    it('gates child rendering on ready === false so untranslated keys never flash', () => {
        let ready = false;
        const useTranslationSpy = vi.spyOn(i18nHooks, 'useTranslation').mockImplementation((() => ({
            t: (key: string) => key,
            i18n: {} as never,
            ready,
        })) as unknown as typeof i18nHooks.useTranslation);

        try {
            const { rerender } = render(
                <RouteNamespaces namespaces={['risks']} fallback={<div>loading-ns</div>}>
                    <div>translated-content</div>
                </RouteNamespaces>,
            );

            expect(screen.getByText('loading-ns')).toBeInTheDocument();
            expect(screen.queryByText('translated-content')).not.toBeInTheDocument();

            ready = true;
            rerender(
                <RouteNamespaces namespaces={['risks']} fallback={<div>loading-ns</div>}>
                    <div>translated-content</div>
                </RouteNamespaces>,
            );

            expect(screen.getByText('translated-content')).toBeInTheDocument();
            expect(screen.queryByText('loading-ns')).not.toBeInTheDocument();
        } finally {
            useTranslationSpy.mockRestore();
        }
    });

    it('renders only a single loading fallback when a lazy child suspends inside an outer Suspense boundary', () => {
        let ready = false;
        const SuspendingChild = lazy(() => new Promise<{ default: () => null }>(() => undefined));
        const useTranslationSpy = vi.spyOn(i18nHooks, 'useTranslation').mockImplementation((() => ({
            t: (key: string) => (key === 'loading.generic' ? 'Loading...' : key),
            i18n: {} as never,
            ready,
        })) as unknown as typeof i18nHooks.useTranslation);

        try {
            const { rerender } = render(
                <Suspense fallback={<div>Loading...</div>}>
                    <RouteNamespaces namespaces={['assets']}>
                        <SuspendingChild />
                    </RouteNamespaces>
                </Suspense>,
            );

            expect(screen.getAllByText('Loading...')).toHaveLength(1);

            ready = true;
            rerender(
                <Suspense fallback={<div>Loading...</div>}>
                    <RouteNamespaces namespaces={['assets']}>
                        <SuspendingChild />
                    </RouteNamespaces>
                </Suspense>,
            );

            expect(screen.getAllByText('Loading...')).toHaveLength(1);
        } finally {
            useTranslationSpy.mockRestore();
        }
    });
});
