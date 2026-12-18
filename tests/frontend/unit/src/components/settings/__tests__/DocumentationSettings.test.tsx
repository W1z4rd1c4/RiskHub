import type * as UserSettingsStorageModule from '@/utils/userSettingsStorage';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { http, HttpResponse } from 'msw';

import { server } from '@test/mocks/server';
import { AuthProviderWithReady, waitForAuthBootstrapReady } from '@test/authBootstrap';
import { createTestQueryClient } from '@test/queryClient';
import { clearAccessToken, setAccessToken } from '@test/accessTokenStoreHarness';
import { DocumentationSettings } from '@/components/settings/DocumentationSettings';
const numberMatcher: unknown = expect.any(Number);


const makeUser = (overrides: Partial<Record<string, unknown>> = {}) => ({
    id: 123,
    email: 'test.user@riskhub.test',
    name: 'Test User',
    role: 'admin',
    role_display_name: 'Administrator',
    permissions: ['*:*'],
    effective_permissions: ['*:*'],
    access_scope: 'global',
    scope_label: 'all',
    ...overrides,
});

const makeDoc = (overrides: Partial<Record<string, unknown>> = {}) => ({
    id: 'admin_getting-started',
    slug: 'getting-started',
    title: 'Getting Started with RiskHub',
    summary: 'Admin onboarding guide.',
    version: '2.0',
    last_updated: '2026-02-16',
    source_of_truth: 'docs/BUSINESS_LOGIC.md',
    content: '# Getting Started with RiskHub\nAdmin onboarding guide.',
    audience: 'admin',
    tags: ['onboarding', 'overview'],
    ...overrides,
});

const adminDocsPayload = {
    documents: [
        makeDoc({
            id: 'admin_incident-quick-reference',
            slug: 'incident-quick-reference',
            title: 'Admin Incident Quick Reference',
            summary: 'Use this first when something is broken.',
            content: '# Admin Incident Quick Reference\nUse this first when something is broken.',
            tags: ['overview', 'troubleshooting'],
        }),
        makeDoc(),
        makeDoc({
            id: 'admin_reports',
            slug: 'reports',
            title: 'Reports & Exports',
            summary: 'Admin reporting guide.',
            content: '# Reports & Exports\nAdmin reporting guide.',
            tags: ['exports', 'workflow'],
        }),
        makeDoc({
            id: 'admin_user-management',
            slug: 'user-management',
            title: 'User Management',
            summary: 'Admin users guide.',
            content: '# User Management\nAdmin users guide.',
            tags: ['access', 'workflow'],
        }),
    ],
};

const userDocsPayload = {
    documents: [
        makeDoc({
            id: 'user_getting-started',
            slug: 'getting-started',
            title: 'Getting Started with RiskHub',
            summary: 'User onboarding guide.',
            content: '# Getting Started with RiskHub\nUser onboarding guide.',
            audience: 'user',
            tags: ['onboarding', 'overview'],
        }),
    ],
};

const linkedDocsPayload = {
    documents: [
        makeDoc({
            id: 'admin_getting-started',
            slug: 'getting-started',
            title: 'Getting Started with RiskHub',
            summary: 'Guide with cross-document link.',
            content: '# Getting Started with RiskHub\nSee [User Management](./user-management.md) for access updates.',
            audience: 'admin',
            tags: ['onboarding'],
        }),
        makeDoc({
            id: 'admin_user-management',
            slug: 'user-management',
            title: 'User Management',
            summary: 'Detailed access governance guide.',
            content: '# User Management\nThis is the user management manual.',
            audience: 'admin',
            tags: ['access'],
        }),
    ],
};

const tocDocsPayload = {
    documents: [
        makeDoc({
            id: 'admin_getting-started',
            slug: 'getting-started',
            title: 'Začínáme s RiskHub',
            summary: 'Onboarding guide.',
            content: '**Na této stránce**\n- [Kde to najdete](#kde-to-najdete)\n\n## Kde to najdete\nSekce.',
            audience: 'admin',
            tags: ['onboarding'],
        }),
    ],
};

vi.mock('@/utils/userSettingsStorage', async () => {
    const actual = await vi.importActual<typeof UserSettingsStorageModule>('@/utils/userSettingsStorage');
    return {
        ...actual,
        syncPreferencesFromServer: vi.fn(() => Promise.resolve(undefined)),
        clearLocalSettings: vi.fn(),
    };
});

async function renderDocumentationSettings() {
    const queryClient = createTestQueryClient();

    render(
        <QueryClientProvider client={queryClient}>
            <MemoryRouter>
                <AuthProviderWithReady>
                    <DocumentationSettings />
                </AuthProviderWithReady>
            </MemoryRouter>
        </QueryClientProvider>,
    );
    await waitForAuthBootstrapReady();
}

const originalScrollTo = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'scrollTo');
let scrollToMock = vi.fn();
const originalScrollIntoView = Object.getOwnPropertyDescriptor(Element.prototype, 'scrollIntoView');
let scrollIntoViewMock = vi.fn();

describe('DocumentationSettings', () => {
    beforeEach(() => {
        setAccessToken('test-token');
        scrollToMock = vi.fn();
        scrollIntoViewMock = vi.fn();
        Object.defineProperty(HTMLElement.prototype, 'scrollTo', {
            configurable: true,
            value: scrollToMock,
        });
        Object.defineProperty(Element.prototype, 'scrollIntoView', {
            configurable: true,
            value: scrollIntoViewMock,
        });
    });

    afterEach(() => {
        clearAccessToken();
        if (originalScrollTo) {
            Object.defineProperty(HTMLElement.prototype, 'scrollTo', originalScrollTo);
        } else {
            Reflect.deleteProperty(HTMLElement.prototype, 'scrollTo');
        }
        if (originalScrollIntoView) {
            Object.defineProperty(Element.prototype, 'scrollIntoView', originalScrollIntoView);
        } else {
            Reflect.deleteProperty(Element.prototype, 'scrollIntoView');
        }
    });

    it('renders audience label and tags on document cards', async () => {
        server.use(
            http.get('*/api/v1/auth/me', () => HttpResponse.json(makeUser({ role: 'admin' }))),
            http.get('*/api/v1/admin/docs', () => HttpResponse.json(adminDocsPayload)),
        );

        await renderDocumentationSettings();

        await screen.findByTestId('settings-doc-card-admin_incident-quick-reference');
        const card = await screen.findByTestId('settings-doc-card-admin_getting-started');
        // The card is one named control (a stretched title button), not a button wrapping headings and tags.
        expect(card.tagName).toBe('BUTTON');
        expect(card).toHaveAccessibleName(/\S/);
        expect(card.querySelector('[data-testid^="settings-doc-tag-"]')).toBeNull();
        expect(screen.getByTestId('settings-docs-audience')).toHaveTextContent('Admin documentation');
        expect(screen.getByTestId('settings-doc-tag-admin_incident-quick-reference-troubleshooting')).toBeInTheDocument();
        expect(screen.getByTestId('settings-doc-tag-admin_getting-started-onboarding')).toBeInTheDocument();
        expect(screen.getByTestId('settings-doc-tag-admin_reports-exports')).toBeInTheDocument();
    });

    it('filters visible documents by selected tag', async () => {
        server.use(
            http.get('*/api/v1/auth/me', () => HttpResponse.json(makeUser({ role: 'admin' }))),
            http.get('*/api/v1/admin/docs', () => HttpResponse.json(adminDocsPayload)),
        );

        await renderDocumentationSettings();

        await screen.findByTestId('settings-doc-card-admin_getting-started');
        const uiUser = userEvent.setup({ delay: null });
        // The tag filter is a pressed-state toggle group; "All" starts pressed.
        expect(screen.getByTestId('settings-docs-filter-all')).toHaveAttribute('aria-pressed', 'true');
        expect(screen.getByTestId('settings-docs-filter-exports')).toHaveAttribute('aria-pressed', 'false');
        await uiUser.click(screen.getByTestId('settings-docs-filter-exports'));

        expect(screen.getByTestId('settings-docs-filter-exports')).toHaveAttribute('aria-pressed', 'true');
        expect(screen.getByTestId('settings-docs-filter-all')).toHaveAttribute('aria-pressed', 'false');
        expect(screen.getByTestId('settings-doc-card-admin_reports')).toBeInTheDocument();
        expect(screen.queryByTestId('settings-doc-card-admin_getting-started')).not.toBeInTheDocument();
        expect(screen.queryByTestId('settings-doc-card-admin_user-management')).not.toBeInTheDocument();
    });

    it('opens linked markdown documents in-reader', async () => {
        server.use(
            http.get('*/api/v1/auth/me', () => HttpResponse.json(makeUser({ role: 'admin' }))),
            http.get('*/api/v1/admin/docs', () => HttpResponse.json(linkedDocsPayload)),
        );

        await renderDocumentationSettings();

        const uiUser = userEvent.setup({ delay: null });
        await uiUser.click(await screen.findByTestId('settings-doc-card-admin_getting-started'));
        await uiUser.click(await screen.findByRole('link', { name: 'User Management' }));

        expect(await screen.findByRole('heading', { level: 2, name: 'User Management' })).toBeInTheDocument();
    });

    it('resets reader scroll to top when opening linked markdown documents', async () => {
        server.use(
            http.get('*/api/v1/auth/me', () => HttpResponse.json(makeUser({ role: 'admin' }))),
            http.get('*/api/v1/admin/docs', () => HttpResponse.json(linkedDocsPayload)),
        );

        await renderDocumentationSettings();

        const uiUser = userEvent.setup({ delay: null });
        await uiUser.click(await screen.findByTestId('settings-doc-card-admin_getting-started'));
        await screen.findByTestId('settings-doc-content-scroll');
        scrollToMock.mockClear();

        await uiUser.click(await screen.findByRole('link', { name: 'User Management' }));

        expect(scrollToMock).toHaveBeenCalledWith({ top: 0, left: 0, behavior: 'auto' });
        expect(scrollIntoViewMock).toHaveBeenCalledWith({ behavior: 'auto', block: 'start' });
    });

    it('shows user audience label for non-admin docs payload', async () => {
        server.use(
            http.get('*/api/v1/auth/me', () => HttpResponse.json(makeUser({ role: 'employee' }))),
            http.get('*/api/v1/admin/docs', () => HttpResponse.json(userDocsPayload)),
        );

        await renderDocumentationSettings();

        await screen.findByTestId('settings-doc-card-user_getting-started');
        expect(screen.getByTestId('settings-docs-audience')).toHaveTextContent('User documentation');
    });

    it('hides maintainer metadata when reading user manuals', async () => {
        server.use(
            http.get('*/api/v1/auth/me', () => HttpResponse.json(makeUser({ role: 'employee' }))),
            http.get('*/api/v1/admin/docs', () => HttpResponse.json(userDocsPayload)),
        );

        await renderDocumentationSettings();

        const uiUser = userEvent.setup({ delay: null });
        await uiUser.click(await screen.findByTestId('settings-doc-card-user_getting-started'));

        expect(await screen.findByRole('heading', { level: 2, name: 'Getting Started with RiskHub' })).toBeInTheDocument();
        expect(screen.queryByText('v2.0')).not.toBeInTheDocument();
        expect(screen.queryByText(/Maintainer reference:/i)).not.toBeInTheDocument();
        expect(screen.queryByText('docs/BUSINESS_LOGIC.md')).not.toBeInTheDocument();
    });

    it('keeps maintainer metadata visible for admin runbooks', async () => {
        server.use(
            http.get('*/api/v1/auth/me', () => HttpResponse.json(makeUser({ role: 'admin' }))),
            http.get('*/api/v1/admin/docs', () => HttpResponse.json(adminDocsPayload)),
        );

        await renderDocumentationSettings();

        const uiUser = userEvent.setup({ delay: null });
        await uiUser.click(await screen.findByTestId('settings-doc-card-admin_getting-started'));

        expect(await screen.findByText('v2.0')).toBeInTheDocument();
        expect(screen.getByText(/Maintainer reference: docs\/BUSINESS_LOGIC\.md/i)).toBeInTheDocument();
    });

    it('scrolls to toc target when clicking in-document toc link', async () => {
        server.use(
            http.get('*/api/v1/auth/me', () => HttpResponse.json(makeUser({ role: 'admin' }))),
            http.get('*/api/v1/admin/docs', () => HttpResponse.json(tocDocsPayload)),
        );

        await renderDocumentationSettings();

        const uiUser = userEvent.setup({ delay: null });
        await uiUser.click(await screen.findByTestId('settings-doc-card-admin_getting-started'));
        scrollToMock.mockClear();
        scrollIntoViewMock.mockClear();

        await uiUser.click(await screen.findByRole('link', { name: 'Kde to najdete' }));

        expect(scrollToMock).toHaveBeenCalledWith({ top: numberMatcher, left: 0, behavior: 'smooth' });
        expect(scrollIntoViewMock).toHaveBeenCalledWith({ behavior: 'smooth', block: 'start' });
    });
});
