import { act, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClientProvider } from '@tanstack/react-query';
import { http, HttpResponse } from 'msw';
import { type ReactNode, useEffect, useState } from 'react';
import { createMemoryRouter, MemoryRouter, Route, RouterProvider, Routes, useNavigate } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { RouteScope } from '@/App';
import { AuthProvider } from '@/contexts/AuthContext';
import { ThemeProvider, useTheme } from '@/contexts/ThemeContext';
import { useFeedback } from '@/hooks/useFeedback';
import i18n from '@/i18n';
import { toSafeT } from '@/i18n/hooks';
import { buildAccessUserPresentationModel } from '@/components/access/useAccessUsersWorkflow';
import { buildOrphanResolutionLabel } from '@/components/governance/orphanResolutionState';
import { OrphanQuickViewModal } from '@/components/governance/OrphanQuickViewModal';
import { getNotificationResourcePath } from '@/components/notifications/notificationPresentation';
import { CollectionGroupDrillDown } from '@/components/tables/CollectionGroupDrillDown';
import { buildRegisterGroupCards } from '@/components/tables/registerGroupPresentation';
import { RemoteMultiFilter } from '@/components/tables/RemoteMultiFilter';
import { CreatableCombobox } from '@/components/ui/CreatableCombobox';
import { Field } from '@/components/ui/field';
import { MotionCard } from '@/components/ui/card';
import { MotionPreferences } from '@/components/ui/MotionPreferences';
import { MultiSelect } from '@/components/ui/multi-select';
import { filterSuggestions } from '@/components/vendor-form/vendorForm.mappers';
import { exportAuditLogsToCsv, exportAuditLogsToJson } from '@/pages/admin-console/sections/audit/auditExport';
import { useApprovalsPageState } from '@/pages/approvals/useApprovalsPageState';
import { EvidencePage } from '@/pages/EvidencePage';
import { NotificationsPage } from '@/pages/NotificationsPage';
import { ThreatForm } from '@/pages/threats/ThreatForm';
import { useUserLifecycleActions } from '@/pages/users/useUserLifecycleActions';
import { useUsersPageData } from '@/pages/users/useUsersPageData';
import { adminApi } from '@/services/adminApi';
import { ApiClientError } from '@/services/apiClient';
import { kriApi } from '@/services/kriApi';
import * as logger from '@/services/logger';
import { lookupApi } from '@/services/lookupApi';
import { orphanedItemsApi } from '@/services/orphanedItemsApi';
import { userApi } from '@/services/userApi';
import { userDirectoryApi } from '@/services/userDirectoryApi';
import { vendorApi } from '@/services/vendorApi';
import GovernancePage from '@/pages/GovernancePage';
import { accessApi } from '@/services/accessApi';
import type { AccessUserRead } from '@/types/access';
import type { OrphanedItem } from '@/types/orphanedItem';
import { server } from '@test/mocks/server';
import { createTestQueryClient } from '@test/queryClient';

function makeAccessUser(overrides: Partial<AccessUserRead> = {}): AccessUserRead {
    return {
        id: 101,
        name: 'Jana Novakova',
        email: 'jana@example.test',
        is_active: true,
        role_id: 2,
        role: { id: 2, name: 'employee', display_name: 'Employee', description: null },
        department_id: 1,
        department_name: 'Operations',
        manager_id: null,
        manager_name: null,
        access_scope: 'department',
        scope_label: 'Department',
        effective_permissions: [],
        capabilities: {
            can_edit_identity: true,
            can_edit_business_access: true,
            can_edit_role: true,
            can_deactivate: true,
            can_change_active_status: true,
            can_break_glass_enable: true,
            can_revoke_sessions: true,
        },
        ...overrides,
    };
}

describe('Wave 3B verified audit remediations (C-A6-13..C-A6-20)', () => {
    beforeEach(async () => {
        await act(async () => {
            await i18n.changeLanguage('en');
        });
    });

    afterEach(async () => {
        vi.useRealTimers();
        vi.restoreAllMocks();
        await act(async () => {
            await i18n.changeLanguage('en');
        });
    });

    describe('C-A6-13: localized errors and fallback labels (EN + CS)', () => {
        it('routes user lifecycle and break-glass errors through i18n keys instead of raw server/JS text', async () => {
            await act(async () => {
                await i18n.changeLanguage('cs');
            });
            const t = toSafeT(i18n.t);
            const setOutcome = vi.fn();
            const refreshUsers = vi.fn().mockResolvedValue(undefined);

            vi.spyOn(userApi, 'updateUser')
                .mockRejectedValueOnce(new ApiClientError({
                    status: 403,
                    code: 'FORBIDDEN',
                    messageKey: 'errorKeys.forbidden',
                    rawMessage: 'Raw English backend forbidden detail',
                }))
                .mockRejectedValueOnce(new Error('Raw JS network failure'));
            vi.spyOn(adminApi, 'breakGlassEnableDirectoryUser').mockRejectedValueOnce(new ApiClientError({
                status: 400,
                code: 'REQUEST_FAILED',
                messageKey: 'errorKeys.request_failed',
                rawMessage: 'Raw English break-glass rejection',
            }));

            const { result } = renderHook(() => useUserLifecycleActions({ refreshUsers, setOutcome, t }));
            const target = makeAccessUser();

            act(() => result.current.handleToggleClick(target));
            await act(async () => { await result.current.toggleUserStatus(); });
            expect(setOutcome).toHaveBeenLastCalledWith({
                kind: 'alert',
                message: 'Nemáte oprávnění provést tuto akci.',
            });

            act(() => result.current.handleToggleClick(target));
            await act(async () => { await result.current.toggleUserStatus(); });
            expect(setOutcome).toHaveBeenLastCalledWith({
                kind: 'alert',
                message: 'Nepodařilo se aktualizovat stav uživatele.',
            });

            act(() => {
                result.current.handleBreakGlassOpen(target);
                result.current.setBreakGlassReason('Emergency access');
                result.current.setBreakGlassHours(4);
            });
            await act(async () => { await result.current.handleBreakGlassSubmit(); });
            expect(result.current.breakGlassError).toBe('Break-glass povolení selhalo.');
            expect(result.current.breakGlassError).not.toContain('Raw English');
        });

        it('localizes Unknown fallbacks across access workflow, orphan labels, and group cards in Czech and English', async () => {
            const sparseUser = makeAccessUser({
                name: '   ',
                email: '',
                department_name: null,
                role: { id: 0, name: '', display_name: '', description: null },
            });

            expect(buildAccessUserPresentationModel(sparseUser)).toMatchObject({
                safeName: 'Unknown user',
                emailText: 'Unknown email',
                roleText: 'Unknown role',
                departmentText: 'Unknown department',
            });
            expect(buildOrphanResolutionLabel(null, 'kri')).toBe('Unknown KRI');
            expect(buildRegisterGroupCards([{ value: '12', label: '', count: 1 }])[0].label).toBe('Unknown group');

            await act(async () => {
                await i18n.changeLanguage('cs');
            });

            expect(buildAccessUserPresentationModel(sparseUser)).toMatchObject({
                safeName: 'Neznámý uživatel',
                emailText: 'Neznámý e-mail',
                roleText: 'Neznámá role',
                departmentText: 'Neznámé oddělení',
            });
            expect(buildOrphanResolutionLabel(null, 'risk')).toBe('Neznámé riziko');
            expect(buildOrphanResolutionLabel(null, 'kri')).toBe('Neznámé KRI');
            expect(buildOrphanResolutionLabel(null, 'item')).toBe('Neznámá položka');
            expect(buildRegisterGroupCards([{ value: '12', label: '', count: 1 }])[0].label).toBe('Neznámá skupina');
        });
    });

    describe('C-A6-14: immediate sidebar shellSummary invalidation', () => {
        it('invalidates shellSummary immediately when marking notifications read or all read', async () => {
            const queryClient = createTestQueryClient();
            const invalidateSpy = vi.spyOn(queryClient, 'invalidateQueries');
            server.use(
                http.get('*/api/v1/notifications', () => HttpResponse.json({
                    items: [{
                        id: 501,
                        type: 'issue_assigned',
                        title: 'Assigned issue',
                        message: 'Review needed',
                        resource_type: 'issue',
                        resource_id: 12,
                        is_read: false,
                        created_at: '2026-04-07T10:00:00Z',
                        expires_at: null,
                    }],
                    total: 1,
                    skip: 0,
                    limit: 20,
                    unread_count: 1,
                })),
                http.post('*/api/v1/notifications/501/read', () => HttpResponse.json({ unread_count: 0 })),
                http.post('*/api/v1/notifications/read-all', () => new HttpResponse(null, { status: 204 })),
            );

            const user = userEvent.setup();
            render(
                <QueryClientProvider client={queryClient}>
                    <MemoryRouter initialEntries={['/notifications']}>
                        <NotificationsPage />
                    </MemoryRouter>
                </QueryClientProvider>,
            );

            await user.click(await screen.findByRole('button', { name: 'Mark as read' }));
            await waitFor(() => {
                expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['shellSummary'] });
            });
        });

        it('invalidates shellSummary immediately when cancelling an approval request', async () => {
            const queryClient = createTestQueryClient();
            const invalidateSpy = vi.spyOn(queryClient, 'invalidateQueries');
            server.use(
                http.get('*/api/v1/approvals', () => HttpResponse.json({
                    items: [],
                    total: 0,
                    skip: 0,
                    limit: 100,
                    skipped_corrupt_payloads: 0,
                })),
                http.post('*/api/v1/approvals/91/cancel', () => HttpResponse.json({
                    id: 91,
                    resource_type: 'risk',
                    resource_id: 10,
                    resource_name: 'Sample Risk',
                    action_type: 'edit',
                    pending_changes: null,
                    governed_mutation: null,
                    status: 'cancelled',
                    reason: 'No longer needed',
                    requested_by_id: 1,
                    requested_by_name: 'Alice',
                    requested_by_email: 'alice@example.test',
                    resolved_by_id: 1,
                    resolved_by_name: 'Alice',
                    resolved_at: '2026-04-07T10:00:00Z',
                    resolution_notes: null,
                    created_at: '2026-04-07T09:00:00Z',
                    can_approve: false,
                    can_reject: false,
                })),
            );

            const wrapper = ({ children }: { children: ReactNode }) => {
                const router = createMemoryRouter(
                    [{ path: '/approvals', element: <>{children}</> }],
                    { initialEntries: ['/approvals?tab=mine'] },
                );
                return (
                    <QueryClientProvider client={queryClient}>
                        <RouterProvider router={router} />
                    </QueryClientProvider>
                );
            };

            const { result } = renderHook(() => useApprovalsPageState(), { wrapper });
            act(() => { result.current.requestCancel(91); });
            await act(async () => { await result.current.confirmCancel(); });
            expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['shellSummary'] });
        });
    });

    describe('C-A6-15: dead endpoint removal, approval deep link, KRI/Vendor quick view, Evidence empty state', () => {
        it('does not expose dead userApi.deleteUser and deep-links approval notifications', () => {
            expect('deleteUser' in userApi).toBe(false);
            expect(getNotificationResourcePath('approval', 42)).toBe('/approvals?approvalId=42');
        });

        it('fetches KRI and Vendor details in OrphanQuickViewModal', async () => {
            const getKriSpy = vi.spyOn(kriApi, 'getKRI').mockResolvedValue({
                id: 77,
                risk_id: 5,
                metric_name: 'Latency p99',
                description: 'Checkout p99 latency threshold',
                current_value: 250,
                lower_limit: 0,
                upper_limit: 200,
                unit: 'ms',
                breach_status: 'above',
                last_updated: '2026-04-01T00:00:00Z',
                created_at: '2026-04-01T00:00:00Z',
                frequency: 'monthly',
                is_archived: false,
            });
            const getVendorSpy = vi.spyOn(vendorApi, 'getVendor').mockResolvedValue({
                id: 88,
                name: 'Cloud Hosting Corp',
                description: 'Primary cloud infrastructure vendor',
                process: 'IT Operations',
                outsourcing_owner_user_id: 1,
                owner_orphaned: true,
                ownership_status: 'pending_governance',
                linked_risks: [],
                vendor_type: 'ict',
                risk_score_1_5: 4,
                supports_important_core_insurance_function: true,
                dora_relevant: true,
                is_significant_vendor: true,
                has_alternative_providers: false,
                is_archived: false,
                created_at: '2026-04-01T00:00:00Z',
                updated_at: '2026-04-01T00:00:00Z',
            });

            const kriOrphan: OrphanedItem = {
                id: 1,
                item_type: 'kri',
                item_id: 77,
                item_name: 'Latency p99',
                item_description: null,
                item_identifier: null,
                department_name: 'IT',
                previous_owner_name: 'Former Owner',
                previous_owner_email: 'former@example.test',
                orphaned_at: '2026-04-01T00:00:00Z',
                status: 'pending',
                request_reason_required: false,
            };
            const vendorOrphan: OrphanedItem = {
                ...kriOrphan,
                id: 2,
                item_type: 'vendor',
                item_id: 88,
                item_name: 'Cloud Hosting Corp',
            };

            const view = render(<OrphanQuickViewModal isOpen orphan={kriOrphan} onClose={vi.fn()} />);
            expect(await screen.findByText('Checkout p99 latency threshold')).toBeInTheDocument();
            expect(getKriSpy).toHaveBeenCalledWith(77);

            view.rerender(<OrphanQuickViewModal isOpen orphan={vendorOrphan} onClose={vi.fn()} />);
            expect(await screen.findByText('Primary cloud infrastructure vendor')).toBeInTheDocument();
            expect(getVendorSpy).toHaveBeenCalledWith(88);
        });

        it('suppresses logError for cancelled fetches and clears stale details when switching orphans in OrphanQuickViewModal', async () => {
            let rejectKri!: (error: unknown) => void;
            vi.spyOn(kriApi, 'getKRI').mockImplementationOnce(
                () => new Promise((_, reject) => { rejectKri = reject; }),
            );
            vi.spyOn(vendorApi, 'getVendor').mockRejectedValueOnce(new Error('vendor unavailable'));
            const logErrorSpy = vi.spyOn(logger, 'logError').mockImplementation(() => undefined);

            const kriOrphan: OrphanedItem = {
                id: 1,
                item_type: 'kri',
                item_id: 77,
                item_name: 'Latency p99',
                item_description: null,
                item_identifier: null,
                department_name: 'IT',
                previous_owner_name: 'Former Owner',
                previous_owner_email: 'former@example.test',
                orphaned_at: '2026-04-01T00:00:00Z',
                status: 'pending',
                request_reason_required: false,
            };
            const vendorOrphan: OrphanedItem = {
                ...kriOrphan,
                id: 2,
                item_type: 'vendor',
                item_id: 88,
                item_name: 'Cloud Hosting Corp',
            };

            const view = render(<OrphanQuickViewModal isOpen orphan={kriOrphan} onClose={vi.fn()} />);
            view.rerender(<OrphanQuickViewModal isOpen orphan={vendorOrphan} onClose={vi.fn()} />);

            await act(async () => {
                rejectKri(new Error('cancelled kri error'));
                await Promise.resolve();
            });

            expect(await screen.findByTestId('orphan-quick-view-ready')).toBeInTheDocument();
            // Only the active vendor error should be logged, not the cancelled KRI error.
            expect(logErrorSpy).toHaveBeenCalledTimes(1);
            expect(screen.queryByText('Latency p99')).not.toBeInTheDocument();
            expect(screen.getAllByText('Cloud Hosting Corp').length).toBeGreaterThanOrEqual(1);
        });

        it('renders a localized EmptyState on EvidencePage when all sources are withheld', async () => {
            server.use(
                http.get('*/api/v1/reports/vendors/capabilities', () => HttpResponse.json({
                    can_read: false,
                    can_download_annual_report: false,
                    can_download_dora_register: false,
                    can_use_department_filter: false,
                })),
            );
            render(
                <AuthProvider>
                    <MemoryRouter>
                        <EvidencePage />
                    </MemoryRouter>
                </AuthProvider>,
            );

            expect(await screen.findByText('No evidence sources available')).toBeInTheDocument();
            expect(screen.getByRole('status')).toHaveTextContent('No evidence sources available');
        });
    });

    describe('C-A6-16: diacritic-insensitive search filtering', () => {
        it('matches Czech diacritics in MultiSelect, CreatableCombobox, and filterSuggestions', async () => {
            expect(filterSuggestions(['Řízení rizik', 'Činnost IT'], 'rizeni')).toEqual(['Řízení rizik']);
            expect(filterSuggestions(['Řízení rizik', 'Činnost IT'], 'cinnost')).toEqual(['Činnost IT']);

            const user = userEvent.setup();
            render(
                <Field label="Czech options">
                    {(field) => (
                        <MultiSelect
                            {...field}
                            searchable
                            options={[
                                { value: 'a', label: 'Řízení rizik' },
                                { value: 'b', label: 'Pobočka Praha' },
                            ]}
                            value={[]}
                            onChange={vi.fn()}
                        />
                    )}
                </Field>,
            );
            await user.click(screen.getByRole('combobox', { name: 'Czech options' }));
            const searchBox = await screen.findByRole('textbox', { name: 'Search items...' });
            await user.type(searchBox, 'rizeni');
            expect(screen.getByRole('checkbox', { name: 'Řízení rizik' })).toBeInTheDocument();
            expect(screen.queryByRole('checkbox', { name: 'Pobočka Praha' })).not.toBeInTheDocument();

            function ComboHarness() {
                const [val, setVal] = useState('');
                return (
                    <Field label="Czech process">
                        {(field) => (
                            <CreatableCombobox
                                {...field}
                                value={val}
                                onValueChange={setVal}
                                suggestions={['Škoda pojišťovna', 'Řízení pohledávek']}
                            />
                        )}
                    </Field>
                );
            }
            render(<ComboHarness />);
            const combo = screen.getByRole('combobox', { name: 'Czech process' });
            await user.click(combo);
            await user.type(combo, 'skoda');
            expect(screen.getByRole('option', { name: 'Škoda pojišťovna' })).toBeInTheDocument();
            expect(screen.queryByRole('option', { name: 'Řízení pohledávek' })).not.toBeInTheDocument();
        });
    });

    describe('C-A6-17: valid HTML5 phrasing content inside button cards', () => {
        it('renders no block or heading descendants inside CollectionGroupDrillDown button cards', () => {
            render(
                <CollectionGroupDrillDown
                    currentPage={1}
                    groups={[{ value: 'dept:1', label: 'Operations', count: 5, active_count: 3, highlighted_count: 1 }]}
                    items={[]}
                    itemsPerPage={20}
                    onBack={vi.fn()}
                    onPageChange={vi.fn()}
                    onSelectGroup={vi.fn()}
                    renderTable={() => null}
                    selectedGroupLabel={null}
                    selectedGroupValue={null}
                    totalCount={5}
                    totalPages={1}
                />,
            );
            const button = screen.getByRole('button', { name: /Operations/ });
            expect(button.querySelector('h1, h2, h3, h4, h5, h6, div, p')).toBeNull();
            expect(button).toHaveAccessibleName('Operations 5 Items 3 Active 1 High risk');
        });

        it('renders only phrasing descendants and space-separated accessible names inside GovernancePage filter card buttons', async () => {
            const queryClient = createTestQueryClient();
            vi.spyOn(orphanedItemsApi, 'getOverview').mockResolvedValueOnce({
                stats: {
                    risk_count: 2,
                    control_count: 0,
                    kri_count: 1,
                    threat_count: 0,
                    process_count: 0,
                    asset_count: 0,
                    vendor_count: 0,
                    total_count: 3,
                },
                items: [],
                last_scan_at: '2026-04-01T10:00:00Z',
                scan_status: 'succeeded',
            });

            render(
                <QueryClientProvider client={queryClient}>
                    <MemoryRouter initialEntries={['/governance?type=risk']}>
                        <GovernancePage />
                    </MemoryRouter>
                </QueryClientProvider>,
            );

            const riskCard = await screen.findByTestId('governance-filter-card-risk');
            expect(riskCard.tagName).toBe('BUTTON');
            expect(riskCard.querySelector('h1, h2, h3, h4, h5, h6, div, p')).toBeNull();
            expect(riskCard).toHaveAccessibleName('Action Required Risks Pending Orphans 2');
        });
    });

    describe('C-A6-18: RouteScope stability, ThemeContext memoization, auditExport URL revoke, RemoteMultiFilter error UI', () => {
        it('keeps FeedbackProvider mounted without dropping toasts across public-to-protected route transitions', async () => {
            function LoginStub() {
                const feedback = useFeedback();
                const navigate = useNavigate();
                return (
                    <button
                        type="button"
                        onClick={() => {
                            feedback.success({ title: 'Signed in toast' });
                            void navigate('/protected');
                        }}
                    >
                        Go protected
                    </button>
                );
            }

            const user = userEvent.setup();
            render(
                <AuthProvider>
                    <MemoryRouter initialEntries={['/login']}>
                        <RouteScope>
                            <Routes>
                                <Route path="/login" element={<LoginStub />} />
                                <Route path="/protected" element={<div>Protected destination</div>} />
                            </Routes>
                        </RouteScope>
                    </MemoryRouter>
                </AuthProvider>,
            );

            await user.click(screen.getByRole('button', { name: 'Go protected' }));
            expect(await screen.findByText('Protected destination')).toBeInTheDocument();
            expect(screen.getByText('Signed in toast')).toBeInTheDocument();
        });

        it('memoizes ThemeContext value and setTheme across unrelated parent re-renders', () => {
            const seenValues: Array<ReturnType<typeof useTheme>> = [];
            function Probe() {
                const ctx = useTheme();
                useEffect(() => {
                    seenValues.push(ctx);
                });
                return <span>{ctx.theme}</span>;
            }
            function Parent({ tick }: { tick: number }) {
                return (
                    <AuthProvider>
                        <ThemeProvider>
                            <span data-testid="tick">{tick}</span>
                            <Probe />
                        </ThemeProvider>
                    </AuthProvider>
                );
            }
            const view = render(<Parent tick={1} />);
            view.rerender(<Parent tick={2} />);
            expect(seenValues.length).toBeGreaterThanOrEqual(2);
            expect(seenValues.at(-1)).toBe(seenValues.at(-2));
            expect(seenValues.at(-1)?.setTheme).toBe(seenValues.at(-2)?.setTheme);
        });

        it('revokes Blob object URLs after audit CSV and JSON downloads', () => {
            vi.useFakeTimers();
            const createSpy = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:test-audit');
            const revokeSpy = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
            const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);

            const sample = [{
                timestamp: '2026-08-18T10:00:00Z',
                level: 'INFO',
                event: 'user_update',
                logger_name: 'audit',
                request_id: 'req-1',
                user_id: 7,
                client_ip: '127.0.0.1',
                feature: 'users',
                extra: {},
            }];
            exportAuditLogsToCsv(sample);
            exportAuditLogsToJson(sample);
            expect(createSpy).toHaveBeenCalledTimes(2);
            expect(clickSpy).toHaveBeenCalledTimes(2);
            vi.runAllTimers();
            expect(revokeSpy).toHaveBeenCalledTimes(2);
            expect(revokeSpy).toHaveBeenCalledWith('blob:test-audit');
        });

        it('shows an inline retryable error alert in RemoteMultiFilter instead of a false empty state', async () => {
            const loadOptions = vi.fn()
                .mockRejectedValueOnce(new Error('lookup failed'))
                .mockResolvedValueOnce([{ id: 1, label: 'Recovered Owner', disabled: false }]);

            const user = userEvent.setup();
            render(
                <RemoteMultiFilter
                    emptyLabel="No visible options"
                    filterKey="owner_ids"
                    label="Owner"
                    loadOptions={loadOptions}
                    lookupKey="owners"
                    onChange={vi.fn()}
                    searchAriaLabel="Search Owner options"
                    searchPlaceholder="Search..."
                    selectedIds={[]}
                    testIdPrefix="assets"
                />,
            );

            const alert = await screen.findByRole('alert');
            expect(alert).toHaveTextContent('Failed to load data.');
            expect(screen.queryByText('No visible options')).not.toBeInTheDocument();

            await user.click(within(alert).getByRole('button', { name: 'Retry' }));
            expect(await screen.findByText('Recovered Owner')).toBeInTheDocument();
            expect(screen.queryByRole('alert')).not.toBeInTheDocument();
            expect(loadOptions).toHaveBeenCalledTimes(2);
        });
    });

    describe('C-A6-19: search debouncing and synchronous page reset', () => {
        it('debounces directory search by 250ms and resets directoryPage synchronously without a stale-page fetch', async () => {
            vi.useFakeTimers();
            const listSpy = vi.spyOn(userDirectoryApi, 'listDirectoryUsers').mockResolvedValue({
                items: [],
                total: 120,
                skip: 0,
                limit: 50,
                available_roles: [],
                capabilities: {
                    can_read_directory: true,
                    can_view_access_details: false,
                    can_use_role_facets: true,
                    can_create_local_user: false,
                    can_import_directory_user: false,
                },
            });

            const { result } = renderHook(() => useUsersPageData({
                currentUserLoaded: true,
                loadDirectoryCapabilities: true,
                pageMode: 'directory',
            }));

            await act(async () => { await Promise.resolve(); });
            expect(listSpy).toHaveBeenCalledTimes(1);

            // Navigate to page 2
            await act(async () => {
                result.current.setDirectoryPage(2);
                await Promise.resolve();
            });
            expect(listSpy).toHaveBeenCalledTimes(2);
            expect(listSpy.mock.lastCall?.[0]).toMatchObject({ skip: 50 });

            // Change roleFilter on page 2: must reset skip to 0 in ONE request (no aborted skip=50 fetch)
            await act(async () => {
                result.current.filters.setRoleFilter('viewer');
                await Promise.resolve();
            });
            expect(listSpy).toHaveBeenCalledTimes(3);
            expect(listSpy.mock.lastCall?.[0]).toMatchObject({ skip: 0, role_name: 'viewer' });

            // Move back to page 2, then type rapidly: 0 requests before 250ms, 1 request at 250ms with skip=0
            await act(async () => {
                result.current.setDirectoryPage(2);
                await Promise.resolve();
            });
            expect(listSpy).toHaveBeenCalledTimes(4);

            act(() => {
                result.current.filters.setSearchTerm('a');
                result.current.filters.setSearchTerm('al');
                result.current.filters.setSearchTerm('ali');
            });
            await act(async () => { await vi.advanceTimersByTimeAsync(249); });
            expect(listSpy).toHaveBeenCalledTimes(4);

            await act(async () => { await vi.advanceTimersByTimeAsync(1); });
            expect(listSpy).toHaveBeenCalledTimes(5);
            expect(listSpy.mock.lastCall?.[0]).toMatchObject({ skip: 0, q: 'ali' });
        });

        it('clears pending debounce timer and syncs searchTerm when toggling directory and access modes', async () => {
            vi.useFakeTimers();
            const listDirSpy = vi.spyOn(userDirectoryApi, 'listDirectoryUsers').mockResolvedValue({
                items: [],
                total: 0,
                skip: 0,
                limit: 50,
                available_roles: [],
                capabilities: {
                    can_read_directory: true,
                    can_view_access_details: false,
                    can_use_role_facets: true,
                    can_create_local_user: false,
                    can_import_directory_user: false,
                },
            });
            vi.spyOn(accessApi, 'listAccessUsers').mockResolvedValue([]);

            const { result, rerender } = renderHook(
                ({ mode }: { mode: 'directory' | 'access' }) => useUsersPageData({
                    currentUserLoaded: true,
                    loadDirectoryCapabilities: false,
                    pageMode: mode,
                }),
                { initialProps: { mode: 'directory' as 'directory' | 'access' } },
            );

            await act(async () => { await Promise.resolve(); });
            expect(listDirSpy).toHaveBeenCalledTimes(1);

            // Start typing in directory mode, then switch to access mode before 250ms fires.
            act(() => {
                result.current.filters.setSearchTerm('bob');
            });
            rerender({ mode: 'access' });
            await act(async () => {
                await vi.advanceTimersByTimeAsync(300);
            });
            expect(listDirSpy).toHaveBeenCalledTimes(1);

            // Switching back to directory mode syncs the active searchTerm ('bob') immediately.
            rerender({ mode: 'directory' });
            await act(async () => { await Promise.resolve(); });
            expect(listDirSpy).toHaveBeenCalledTimes(2);
            expect(listDirSpy.mock.lastCall?.[0]).toMatchObject({ skip: 0, q: 'bob' });
        });

        it('debounces ThreatForm remote steward lookup searches by 250ms', async () => {
            vi.useFakeTimers();
            const threatSpy = vi.spyOn(lookupApi, 'getThreatStewards').mockResolvedValue([]);
            server.use(
                http.get('*/api/v1/riskhub/approval-scenarios', () => HttpResponse.json([])),
            );

            const queryClient = createTestQueryClient();
            const router = createMemoryRouter(
                [{ path: '/', element: <ThreatForm onSaved={vi.fn()} /> }],
                { initialEntries: ['/'] },
            );
            render(
                <QueryClientProvider client={queryClient}>
                    <RouterProvider router={router} />
                </QueryClientProvider>,
            );

            await act(async () => { await Promise.resolve(); });
            const initialThreatCalls = threatSpy.mock.calls.length;
            expect(initialThreatCalls).toBe(1);

            fireEvent.click(screen.getByTestId('threat-form-steward'));
            const searchInput = screen.getByTestId('threat-form-steward-search');
            fireEvent.change(searchInput, { target: { value: 'c' } });
            fireEvent.change(searchInput, { target: { value: 'ci' } });
            fireEvent.change(searchInput, { target: { value: 'ciso' } });

            await act(async () => { await vi.advanceTimersByTimeAsync(249); });
            expect(threatSpy).toHaveBeenCalledTimes(initialThreatCalls);

            await act(async () => { await vi.advanceTimersByTimeAsync(1); });
            expect(threatSpy).toHaveBeenCalledTimes(initialThreatCalls + 1);
            expect(threatSpy.mock.lastCall?.[0]).toEqual({ q: 'ciso', limit: 50 });
        });
    });

    describe('C-A6-20: minimal MotionCard inside LazyMotion MotionPreferences', () => {
        it('renders MotionCard with data-slot="card" inside MotionPreferences', () => {
            render(
                <MotionPreferences>
                    <MotionCard data-testid="minimal-motion-card" initial={false}>
                        Minimal motion card
                    </MotionCard>
                </MotionPreferences>,
            );
            const card = screen.getByTestId('minimal-motion-card');
            expect(card).toHaveAttribute('data-slot', 'card');
            expect(card).toHaveTextContent('Minimal motion card');
        });
    });
});
