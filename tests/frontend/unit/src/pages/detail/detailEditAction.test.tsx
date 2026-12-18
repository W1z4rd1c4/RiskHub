import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import type { ReactElement } from 'react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { describe, expect, it } from 'vitest';

import { buttonVariants } from '@/components/ui/button';
import { AuthProvider } from '@/contexts/AuthContext';
import { FeedbackProvider } from '@/contexts/FeedbackContext';
import { LanguageProvider } from '@/contexts/LanguageContext';
import { AssetDetailPage } from '@/pages/AssetDetailPage';
import { ControlDetailPage } from '@/pages/ControlDetailPage';
import { KRIDetailPage } from '@/pages/KRIDetailPage';
import { ProcessDetailPage } from '@/pages/ProcessDetailPage';
import { RiskDetailPage } from '@/pages/RiskDetailPage';
import { ThreatDetailPage } from '@/pages/ThreatDetailPage';
import { VendorDetailPage } from '@/pages/VendorDetailPage';
import { applyBootstrappedSession } from '@/services/session';
import { mockAuthUser } from '@test/mocks/handlers';
import { server } from '@test/mocks/server';
import { createTestQueryClient } from '@test/queryClient';

import { controlFixture, kriFixture, riskFixture } from '../__tests__/pageFixtures';

/**
 * #186 / audit 2026-09-30 §4.7 (PG-08): the ordinary Edit action looks and behaves the
 * same on every entity detail header that offers one — a visibly labelled `outline`
 * button with the shared Pencil icon, placed among the header actions — and still opens
 * that entity's existing edit surface. (Issue detail has no Edit action: its changes go
 * through the workflow tab, and a presentation change must not add a mutation.)
 */

const PROTECTED_CAPABILITIES = {
    ...Object.fromEntries([
        'can_create_linked_risk', 'can_create_linked_control', 'can_create_linked_kri',
        'can_link_risk', 'can_link_control', 'can_link_kri', 'can_view_linked_risks',
        'can_view_linked_controls', 'can_view_linked_kris', 'can_create_issue',
        'can_view_contracts', 'can_manage_contracts', 'can_view_sub_outsourcing',
        'can_manage_sub_outsourcing', 'can_view_asset_links', 'can_manage_asset_links',
        'can_manage_process_links',
    ].map((key) => [key, false])),
    can_read: true, can_update: true, can_archive: false, can_restore: false,
    protected_change_requires_approval: false, can_request_change: false,
    can_cancel_pending_change: false, has_pending_change: false, business_edit_blocked: false,
};

function protectedRecord(entity: string, canUpdate: boolean) {
    return {
        id: 7, name: 'Record 7', l1_process: 'Record 7', f_code: 'P7', l0_area: 'Operations',
        process: 'Operations', outsourcing_owner_user_id: 1, linked_risks: [], vendor_type: 'ict',
        risk_score_1_5: 1, supports_important_core_insurance_function: false, dora_relevant: false,
        is_significant_vendor: false, has_alternative_providers: false,
        owner_orphaned: false, business_owner_orphaned: false, ict_owner_orphaned: false,
        ownership_status: 'assigned', stewardship_status: 'assigned',
        created_at: '2026-10-01T10:00:00Z', updated_at: '2026-10-01T10:00:00Z', is_archived: false,
        capabilities: { ...PROTECTED_CAPABILITIES, can_update: canUpdate },
        ...(entity === 'threat' ? { threat_steward_orphaned: false } : {}),
    };
}

interface EditCase {
    entity: string;
    collection: string;
    element: ReactElement;
    label: string;
    /** The detail record; `canUpdate` is its `capabilities.can_update`. */
    record: (canUpdate: boolean) => object;
    /** Where Edit leads: the entity edit route, or (KRI) the edit dialog. */
    opens: { route: string } | { dialog: RegExp };
}

const CASES: readonly EditCase[] = [
    {
        entity: 'risk', collection: 'risks', element: <RiskDetailPage />, label: 'Edit risk',
        record: (canUpdate) => riskFixture({ id: 7, name: 'Record 7', capabilities: { can_update: canUpdate } }),
        opens: { route: '/risks/7/edit' },
    },
    {
        entity: 'control', collection: 'controls', element: <ControlDetailPage />, label: 'Edit control',
        record: (canUpdate) => controlFixture({ id: 7, name: 'Record 7', capabilities: { can_update: canUpdate } }),
        opens: { route: '/controls/7/edit' },
    },
    {
        entity: 'kri', collection: 'kris', element: <KRIDetailPage />, label: 'Edit KRI',
        record: (canUpdate) => kriFixture({ id: 7, metric_name: 'Record 7', capabilities: { can_update: canUpdate } }),
        opens: { dialog: /Edit KRI/ },
    },
    { entity: 'asset', collection: 'assets', element: <AssetDetailPage />, label: 'Edit asset', record: (canUpdate) => protectedRecord('asset', canUpdate), opens: { route: '/assets/7/edit' } },
    { entity: 'process', collection: 'processes', element: <ProcessDetailPage />, label: 'Edit process', record: (canUpdate) => protectedRecord('process', canUpdate), opens: { route: '/processes/7/edit' } },
    { entity: 'threat', collection: 'threats', element: <ThreatDetailPage />, label: 'Edit threat', record: (canUpdate) => protectedRecord('threat', canUpdate), opens: { route: '/threats/7/edit' } },
    { entity: 'vendor', collection: 'vendors', element: <VendorDetailPage />, label: 'Edit vendor', record: (canUpdate) => protectedRecord('vendor', canUpdate), opens: { route: '/vendors/7/edit' } },
];

function setup({ collection, record, element }: EditCase, canUpdate = true) {
    applyBootstrappedSession({ token: 'detail-session', user: mockAuthUser });
    server.use(
        http.get(`*/api/v1/${collection}/:id`, () => HttpResponse.json(record(canUpdate))),
        http.get(`*/api/v1/${collection}/:id/*`, () => HttpResponse.json([])),
        http.get('*/api/v1/risks', () => HttpResponse.json({ items: [], total: 0, offset: 0, limit: 100 })),
        ...['vendors', 'assets', 'processes', 'threats'].map((list) => (
            http.get(`*/api/v1/${list}`, () => HttpResponse.json({ items: [], total: 0, offset: 0, limit: 100 }))
        )),
        http.get('*/api/v1/kris/overdue', () => HttpResponse.json([])),
        http.get('*/api/v1/ict-register/reference/closed-lists', () => HttpResponse.json({ lists: [] })),
        http.get('*/api/v1/ict-register/reference/ict-service-taxonomy', () => HttpResponse.json({ services: [], cloud_service_codes: [] })),
    );
    const router = createMemoryRouter([
        { path: `/${collection}/:id`, element },
        { path: `/${collection}/:id/edit`, element: <h1>Edit route</h1> },
        { path: `/${collection}`, element: <h1>Register</h1> },
    ], { initialEntries: [`/${collection}/7`] });
    render(<QueryClientProvider client={createTestQueryClient()}><AuthProvider><LanguageProvider><FeedbackProvider>
        <RouterProvider router={router} />
    </FeedbackProvider></LanguageProvider></AuthProvider></QueryClientProvider>);
    return { router, user: userEvent.setup({ delay: null }) };
}

describe.each(CASES.filter(({ entity }) => entity === 'risk' || entity === 'control'))('$entity pending state', (testCase) => {
    it.each([
        ['has_pending_delete_approval', 'Archive pending approval'],
        ['has_pending_update_approval', 'Update pending approval'],
    ])('reflects %s alongside the current record status', async (flag, label) => {
        const capabilities = { [flag]: true, can_archive_immediately: true };
        const { user } = setup({
            ...testCase,
            record: () => testCase.entity === 'risk'
                ? riskFixture({ id: 7, name: 'Record 7', capabilities })
                : controlFixture({ id: 7, name: 'Record 7', capabilities }),
        });
        const heading = await screen.findByRole('heading', { level: 1, name: 'Record 7' });
        const header = within(heading.closest('header') as HTMLElement);
        expect(header.getByText(label)).toBeInTheDocument();
        await user.click(header.getByRole('button', { name: /archive/i }));
        expect(await screen.findByRole('alertdialog')).toHaveTextContent(label);
    });
});

describe.each(CASES)('$entity detail header Edit action', (testCase) => {
    it('is the shared labelled outline Edit button with the Pencil icon and opens the edit surface', async () => {
        const { router, user } = setup(testCase);
        const heading = await screen.findByRole('heading', { level: 1, name: 'Record 7' }, { timeout: 5_000 });
        const header = heading.closest('header');
        expect(header).not.toBeNull();

        const edit = within(header as HTMLElement).getByRole('button', { name: testCase.label });
        // Visible label policy: the name is the button's own text, never an icon-only aria-label.
        expect(edit).toHaveTextContent(testCase.label);
        expect(edit).not.toHaveAttribute('aria-label');
        expect(edit).toHaveAttribute('type', 'button');
        // One variant for the same role on every detail page: the outline secondary.
        expect(edit).toHaveClass(...buttonVariants({ variant: 'outline' }).split(/\s+/));
        expect(edit).not.toHaveClass('bg-accent');
        // One icon: the decorative lucide Pencil.
        const icons = edit.querySelectorAll('svg');
        expect(icons).toHaveLength(1);
        expect(icons[0]).toHaveClass('lucide-pencil');
        expect(icons[0]).toHaveAttribute('aria-hidden', 'true');

        await user.click(edit);
        if ('route' in testCase.opens) {
            expect(router.state.location.pathname).toBe(testCase.opens.route);
        } else {
            expect(await screen.findByRole('dialog', { name: testCase.opens.dialog })).toBeInTheDocument();
        }
    });
});

describe.each(CASES)('$entity detail header without the update capability', (testCase) => {
    it('offers no Edit action when capabilities.can_update is false', async () => {
        setup(testCase, false);
        const heading = await screen.findByRole('heading', { level: 1, name: 'Record 7' }, { timeout: 5_000 });
        const header = heading.closest('header');
        expect(header).not.toBeNull();

        // The presentation component never replaces the page's backend capability gate.
        expect(within(header as HTMLElement).queryByRole('button', { name: testCase.label })).toBeNull();
        expect(screen.queryByRole('button', { name: testCase.label })).toBeNull();
        // Not vacuous if the label is renamed: no Edit-like action in either locale either.
        expect(screen.queryAllByRole('button', { name: /^(edit|upravit)\b/i }).map((button) => button.textContent)).toEqual([]);
    });
});
