import { matchPath } from 'react-router-dom';

import { PROTECTED_NAMESPACES, type Namespace } from '@/i18n';

const EMPTY_NAMESPACES: readonly Namespace[] = [];

export const INDEX_DASHBOARD_NAMESPACES: readonly Namespace[] = ['dashboard'];

/**
 * Per-route non-boot, non-shell i18n namespaces.
 *
 * Boot namespaces (`common`, `auth`, `errorKeys`) are loaded by `App`, and
 * shell namespaces (`navigation`, `layout`, `notifications`) are loaded by
 * `ProtectedApplication`. Splitting domain namespaces by route keeps heavy
 * bundles like `admin.json` (~10-12 KB gz) off non-admin sessions and cuts
 * initial protected boot by ~35-40 KB gz.
 */
export const ROUTE_NAMESPACES: Readonly<Record<string, readonly Namespace[]>> = {
    // RoleBasedIndex redirects Platform Admins to /admin before mounting
    // RouteNamespaces around DashboardPage so Platform Admins never download
    // i18n-*-dashboard on `/`.
    index: EMPTY_NAMESPACES,
    settings: ['admin', 'settings'],
    users: ['admin', 'settings'],
    'users-new': ['admin'],
    'not-found': EMPTY_NAMESPACES,
    approvals: ['approvals', 'assets', 'kris', 'processes', 'risks', 'threats', 'vendors'],
    notifications: EMPTY_NAMESPACES,
    controls: ['controls', 'kris', 'risks'],
    'controls-new': ['controls', 'risks', 'vendors'],
    'controls-detail': ['controls', 'issues', 'kris', 'risks', 'vendors'],
    'controls-edit': ['controls', 'risks'],
    risks: ['risks'],
    'risks-new': ['risks', 'vendors'],
    'risks-detail': ['assets', 'controls', 'issues', 'kris', 'processes', 'risks', 'vendors'],
    'risks-edit': ['risks'],
    issues: ['issues'],
    'issues-new': ['issues'],
    'issues-detail': ['issues'],
    kris: ['controls', 'kris', 'risks'],
    'kris-new': ['approvals', 'assets', 'kris', 'processes', 'vendors'],
    'kris-detail': ['controls', 'issues', 'kris', 'risks', 'vendors'],
    vendors: ['vendors'],
    'vendors-new': ['approvals', 'assets', 'controls', 'issues', 'kris', 'processes', 'risks', 'threats', 'vendors'],
    'vendors-detail': ['approvals', 'assets', 'controls', 'issues', 'kris', 'processes', 'risks', 'threats', 'vendors'],
    'vendors-edit': ['approvals', 'assets', 'controls', 'issues', 'kris', 'processes', 'risks', 'threats', 'vendors'],
    processes: ['processes'],
    'processes-new': ['approvals', 'assets', 'processes', 'threats', 'vendors'],
    'processes-detail': ['approvals', 'assets', 'processes', 'threats', 'vendors'],
    'processes-edit': ['approvals', 'assets', 'processes', 'threats', 'vendors'],
    assets: ['assets'],
    'assets-new': ['approvals', 'assets', 'processes', 'threats', 'vendors'],
    'assets-detail': ['approvals', 'assets', 'processes', 'threats', 'vendors'],
    'assets-edit': ['approvals', 'assets', 'processes', 'threats', 'vendors'],
    threats: ['threats'],
    'threats-new': ['approvals', 'assets', 'processes', 'threats', 'vendors'],
    'threats-detail': ['approvals', 'assets', 'processes', 'threats', 'vendors'],
    'threats-edit': ['approvals', 'assets', 'processes', 'threats', 'vendors'],
    'ict-register-index': EMPTY_NAMESPACES,
    'ict-register-dq': ['ictRegisterDq', 'vendors'],
    'ict-register-committee': EMPTY_NAMESPACES,
    departments: ['controls', 'dashboard', 'kris', 'risks'],
    'departments-detail': [
        'admin',
        'approvals',
        'assets',
        'controls',
        'dashboard',
        'issues',
        'kris',
        'processes',
        'risks',
        'settings',
        'threats',
        'vendors',
    ],
    governance: ['admin', 'controls', 'risks'],
    'activity-log': ['admin', 'controls'],
    evidence: ['evidence', 'vendors'],
    'vendor-reports': ['vendors'],
    'audit-trail': ['admin', 'controls'],
    'risk-hub': ['admin', 'settings'],
    admin: ['admin', 'settings'],
    'admin-docs': EMPTY_NAMESPACES,
};

export function getRouteNamespaces(routeKey: string): readonly Namespace[] {
    return ROUTE_NAMESPACES[routeKey] ?? PROTECTED_NAMESPACES;
}

export function getRouteNamespacesForPathname(
    pathname: string,
    routes: readonly { key: string; index?: boolean; path?: string }[],
): readonly Namespace[] {
    for (const route of routes) {
        if (route.index && (pathname === '/' || pathname === '')) {
            return getRouteNamespaces(route.key);
        }
        if (route.path && route.path !== '*') {
            const pattern = `/${route.path.replace(/^\//, '')}`;
            if (matchPath({ path: pattern, end: true }, pathname) !== null) {
                return getRouteNamespaces(route.key);
            }
        }
    }
    return EMPTY_NAMESPACES;
}
