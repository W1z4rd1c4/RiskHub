import type * as ActualI18nHooks from '@/i18n/hooks';
const { getAuditLogsMock, getCapabilitiesMock, getLogConfigMock, updateLogConfigMock, getLookupUsersMock } = vi.hoisted(() => ({ getAuditLogsMock: vi.fn(), getCapabilitiesMock: vi.fn(), getLogConfigMock: vi.fn(), updateLogConfigMock: vi.fn(), getLookupUsersMock: vi.fn() }));
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { HTMLAttributes, ReactNode } from 'react';
import { createTestQueryClient } from '@test/queryClient';
import { renderWithQueryClient } from '@test/utils';

import { ApiClientError } from '@/services/apiClient';

const invalidateQueriesMock = vi.fn();
const writeClipboardMock = vi.fn<Clipboard['writeText']>();
const createObjectURLMock = vi.fn<typeof URL.createObjectURL>();
let latestQueryClient: ReturnType<typeof createTestQueryClient> | null = null;

vi.mock('framer-motion', () => ({
    AnimatePresence: ({ children }: { children: ReactNode }) => <>{children}</>,
    motion: {
        div: ({ children, ...props }: HTMLAttributes<HTMLDivElement>) => <div {...props}>{children}</div>,
    },
}));

vi.mock('@/i18n/hooks', async (importOriginal) => ({
    // `useFormat` / `translateUiMessage` stay real (locale en); only `useTranslation` is stubbed.
    ...(await importOriginal<typeof ActualI18nHooks>()),
    useTranslation: () => ({
        t: (key: string, options?: { count?: number }) => (options?.count ? `${key}: ${options.count}` : key),
        i18n: { language: 'en' },
    }),
}));

vi.mock('@/i18n/formatters', () => ({
    formatDateTimeValue: (value: string) => `formatted:${value}`,
}));

vi.mock('@/components/ui/ThemedSelect', () => ({
    ThemedSelect: ({
        value,
        onValueChange,
        options,
        placeholder,
        triggerAriaLabel,
        allowEmpty,
        emptyLabel,
    }: {
        value: string;
        onValueChange: (value: string) => void;
        options: Array<{ value: string; label: string }>;
        placeholder?: string;
        triggerAriaLabel?: string;
        allowEmpty?: boolean;
        emptyLabel?: string;
    }) => (
        <select aria-label={triggerAriaLabel ?? placeholder ?? 'select'} value={value} onChange={(event) => onValueChange(event.target.value)}>
            {allowEmpty && <option value="">{emptyLabel ?? placeholder ?? 'None'}</option>}
            {options.map((option) => (
                <option key={option.value} value={option.value}>
                    {option.label}
                </option>
            ))}
        </select>
    ),
}));

vi.mock('@/services/adminApi', () => ({
    adminApi: {
        getAuditLogs: getAuditLogsMock,
        getCapabilities: getCapabilitiesMock,
        getLogConfig: getLogConfigMock,
        updateLogConfig: updateLogConfigMock,
    },
}));

vi.mock('@/services/lookupApi', () => ({
    lookupApi: {
        getUsers: getLookupUsersMock,
    },
}));

import { AuditLogsPanel } from '@/pages/admin-console/sections/AdminConsoleAuditPanels';

function createAuditQueryClient() {
    const queryClient = createTestQueryClient();
    latestQueryClient = queryClient;
    const originalInvalidate = queryClient.invalidateQueries.bind(queryClient);
    queryClient.invalidateQueries = ((...args: Parameters<typeof queryClient.invalidateQueries>) => {
        invalidateQueriesMock(...args);
        return originalInvalidate(...args);
    });

    return queryClient;
}

function renderAuditLogsPanel() {
    return renderWithQueryClient(<AuditLogsPanel />, { queryClient: createAuditQueryClient() });
}

function auditLogsPayload() {
    return {
        entries: [
            {
                timestamp: '2026-04-25T10:00:00Z',
                level: 'INFO',
                event: 'user_update',
                logger_name: 'audit',
                request_id: 'req-1',
                user_id: 7,
                client_ip: '127.0.0.1',
                feature: 'users',
                extra: { target: 'user', changed: true },
            },
            {
                timestamp: '2026-04-25T11:00:00Z',
                level: 'INFO',
                event: 'risk_create',
                logger_name: 'audit',
                request_id: 'req-2',
                user_id: null,
                client_ip: null,
                feature: 'risks',
                extra: { risk_id: 'R-1' },
            },
        ],
        total_lines: 2,
        file_path: '/tmp/audit.log',
    };
}

describe('AuditLogsPanel', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        getLogConfigMock.mockResolvedValue({
            app_log_rotation_size_mb: 25,
            app_log_retention_count: 5,
            audit_log_rotation_size_mb: 50,
            audit_log_retention_count: 10,
        });
        updateLogConfigMock.mockResolvedValue({
            app_log_rotation_size_mb: 30,
            app_log_retention_count: 5,
            audit_log_rotation_size_mb: 50,
            audit_log_retention_count: 10,
        });
        getCapabilitiesMock.mockResolvedValue({
            can_revoke_sessions: true,
            can_run_directory_check_all: true,
            can_update_log_config: true,
            can_export_loaded_audit_logs: true,
        });
        getAuditLogsMock.mockResolvedValue(auditLogsPayload());
        getLookupUsersMock.mockResolvedValue([
            { id: 7, name: 'Ada Lovelace', email: 'ada@example.test' },
        ]);
        Object.defineProperty(URL, 'createObjectURL', {
            configurable: true,
            value: createObjectURLMock.mockReturnValue('blob:audit-export'),
        });
        Object.defineProperty(navigator, 'clipboard', {
            configurable: true,
            value: { writeText: writeClipboardMock.mockResolvedValue(undefined) },
        });
    });

    it('loads and saves log rotation settings', async () => {
        renderAuditLogsPanel();

        const sizeInput = await screen.findByDisplayValue('25');
        fireEvent.change(sizeInput, { target: { value: '30' } });
        await waitFor(() => {
            expect(sizeInput).toHaveValue(30);
        });
        fireEvent.click(screen.getByRole('button', { name: 'audit.save_settings' }));

        await waitFor(() => {
            expect(updateLogConfigMock).toHaveBeenCalledWith({
                app_log_rotation_size_mb: 30,
                app_log_retention_count: 5,
                audit_log_rotation_size_mb: 50,
                audit_log_retention_count: 10,
            });
        });
        await waitFor(() => {
            expect(invalidateQueriesMock).toHaveBeenCalledWith({ queryKey: ['logConfig'] });
        });
        expect(await screen.findByText('audit.settings_saved_notice')).toBeInTheDocument();
    });

    it('programmatically labels each log rotation input', async () => {
        renderAuditLogsPanel();

        const inputs = await screen.findAllByRole('spinbutton');
        expect(inputs).toHaveLength(4);
        inputs.forEach((input) => expect(input).toHaveAccessibleName());
    });

    it('blocks invalid values for every log setting and clears only the corrected field error', async () => {
        renderAuditLogsPanel();

        const inputs = await screen.findAllByRole('spinbutton');
        const saveButton = screen.getByRole('button', { name: 'audit.save_settings' });
        const initialValues = ['25', '5', '50', '10'];

        for (const [index, input] of inputs.entries()) {
            for (const invalidValue of ['0', '501', '1.5', '']) {
                fireEvent.change(input, { target: { value: invalidValue } });
                expect(input).toHaveAttribute('aria-invalid', 'true');
                expect(input.getAttribute('aria-describedby')).toBeTruthy();
                expect(document.getElementById(input.getAttribute('aria-describedby')!.split(' ').at(-1)!))
                    .toHaveTextContent('audit.value_between');
                expect(saveButton).toBeDisabled();
                fireEvent.click(saveButton);
                expect(updateLogConfigMock).not.toHaveBeenCalled();

                fireEvent.change(input, { target: { value: initialValues[index] } });
                expect(input).not.toHaveAttribute('aria-invalid');
                expect(saveButton).toBeEnabled();
            }
        }
    });

    it('accepts both inclusive bounds for all four log settings', async () => {
        renderAuditLogsPanel();

        const inputs = await screen.findAllByRole('spinbutton');
        const saveButton = screen.getByRole('button', { name: 'audit.save_settings' });
        inputs.forEach((input) => fireEvent.change(input, { target: { value: '1' } }));
        expect(saveButton).toBeEnabled();
        inputs.forEach((input) => fireEvent.change(input, { target: { value: '500' } }));
        expect(saveButton).toBeEnabled();
        fireEvent.click(saveButton);

        await waitFor(() => {
            expect(updateLogConfigMock).toHaveBeenCalledWith({
                app_log_rotation_size_mb: 500,
                app_log_retention_count: 500,
                audit_log_rotation_size_mb: 500,
                audit_log_retention_count: 500,
            });
        });
    });

    it('announces a pending log settings save', async () => {
        updateLogConfigMock.mockReturnValueOnce(new Promise(() => {}));
        renderAuditLogsPanel();

        await screen.findByDisplayValue('25');
        fireEvent.click(screen.getByRole('button', { name: 'audit.save_settings' }));

        const save = await screen.findByRole('button', { name: /audit.saving/ });
        expect(save).toBeDisabled();
        expect(save).toHaveAttribute('aria-busy', 'true');
    });

    it('keeps saved log rotation settings authoritative over stale cached config', async () => {
        getLogConfigMock
            .mockResolvedValueOnce({
                app_log_rotation_size_mb: 25,
                app_log_retention_count: 5,
                audit_log_rotation_size_mb: 50,
                audit_log_retention_count: 10,
            })
            .mockReturnValueOnce(new Promise(() => undefined));

        renderAuditLogsPanel();

        const sizeInput = await screen.findByDisplayValue('25');
        fireEvent.change(sizeInput, { target: { value: '30' } });
        fireEvent.click(screen.getByRole('button', { name: 'audit.save_settings' }));

        await waitFor(() => {
            expect(updateLogConfigMock).toHaveBeenCalledTimes(1);
        });
        expect(await screen.findByText('audit.settings_saved_notice')).toBeInTheDocument();
        expect(screen.getByDisplayValue('30')).toBeInTheDocument();
        expect(screen.queryByDisplayValue('25')).not.toBeInTheDocument();
        expect(latestQueryClient?.getQueryData(['logConfig'])).toEqual({
            app_log_rotation_size_mb: 30,
            app_log_retention_count: 5,
            audit_log_rotation_size_mb: 50,
            audit_log_retention_count: 10,
        });
    });

    it('preserves unsaved log rotation edits across log config refetches', async () => {
        getLogConfigMock
            .mockResolvedValueOnce({
                app_log_rotation_size_mb: 25,
                app_log_retention_count: 5,
                audit_log_rotation_size_mb: 50,
                audit_log_retention_count: 10,
            })
            .mockResolvedValueOnce({
                app_log_rotation_size_mb: 99,
                app_log_retention_count: 9,
                audit_log_rotation_size_mb: 99,
                audit_log_retention_count: 9,
            });

        renderAuditLogsPanel();

        const sizeInput = await screen.findByDisplayValue('25');
        fireEvent.change(sizeInput, { target: { value: '30' } });
        await waitFor(() => {
            expect(sizeInput).toHaveValue(30);
        });

        await latestQueryClient?.refetchQueries({ queryKey: ['logConfig'] });

        expect(await screen.findByDisplayValue('30')).toBeInTheDocument();
        expect(screen.queryByDisplayValue('99')).not.toBeInTheDocument();
    });

    it('renders audit logs, filters by event, opens details, and copies details', async () => {
        getAuditLogsMock.mockImplementation((params?: { event_type?: string; lines?: number }) => {
            const payload = auditLogsPayload();
            return Promise.resolve(params?.event_type
                ? { ...payload, entries: payload.entries.filter((entry) => entry.event === params.event_type) }
                : payload);
        });
        renderAuditLogsPanel();

        expect(await screen.findAllByText('audit.events.user_update')).not.toHaveLength(0);
        fireEvent.change(screen.getByLabelText('audit.all_events'), { target: { value: 'user_update' } });

        await waitFor(() => {
            expect(getAuditLogsMock).toHaveBeenLastCalledWith({ lines: 100, event_type: 'user_update' });
        });
        expect(screen.getByRole('option', { name: 'audit.events.risk_create' })).toBeInTheDocument();

        fireEvent.change(screen.getByLabelText('audit.last_n: 100'), { target: { value: '50' } });
        await waitFor(() => {
            expect(getAuditLogsMock).toHaveBeenCalledWith({ lines: 50, event_type: undefined });
            expect(getAuditLogsMock).toHaveBeenCalledWith({ lines: 50, event_type: 'user_update' });
        });
        expect(screen.getByRole('option', { name: 'audit.events.risk_create' })).toBeInTheDocument();

        await screen.findAllByText('audit.events.user_update');
        const firstRow = screen.getAllByText('audit.events.user_update').find((element) => element.closest('tr'))?.closest('tr');
        expect(firstRow).not.toBeNull();
        fireEvent.click(within(firstRow as HTMLTableRowElement).getByRole('button', { name: 'audit.view' }));

        expect(await screen.findByText(/"target": "user"/)).toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: 'audit.details_modal.copy' }));

        await waitFor(() => {
            expect(writeClipboardMock).toHaveBeenCalledWith(expect.stringContaining('"changed": true'));
        });
        expect(await screen.findByRole('button', { name: 'audit.details_modal.copied' })).toBeInTheDocument();
    });

    it('announces the "Copied" confirmation in a polite live region (GAP-D-27)', async () => {
        renderAuditLogsPanel();

        const firstRow = (await screen.findAllByText('audit.events.user_update')).find((element) => element.closest('tr'))?.closest('tr');
        fireEvent.click(within(firstRow as HTMLTableRowElement).getByRole('button', { name: 'audit.view' }));
        fireEvent.click(await screen.findByRole('button', { name: 'audit.details_modal.copy' }));

        const dialog = screen.getByRole('dialog');
        await waitFor(() => {
            expect(within(dialog).getAllByRole('status').some((node) => node.textContent === 'audit.details_modal.copied')).toBe(true);
        });
    });

    it('renders a retryable error state, not an empty feed, when the audit logs fail to load (GAP-C-11)', async () => {
        getAuditLogsMock.mockRejectedValue(new ApiClientError({ status: 500, messageKey: 'errorKeys.server', rawMessage: 'boom' }));
        renderAuditLogsPanel();

        const alert = await screen.findByRole('alert');
        expect(alert).toBeInTheDocument();
        expect(screen.queryByText('audit.no_events')).not.toBeInTheDocument();

        getAuditLogsMock.mockResolvedValue(auditLogsPayload());
        fireEvent.click(within(alert).getByRole('button'));
        expect(await screen.findAllByText('audit.events.user_update')).not.toHaveLength(0);
    });

    it('keeps the saved-settings notice, with its restart caveat, until it is dismissed or the form is edited again', async () => {
        renderAuditLogsPanel();

        const sizeInput = await screen.findByDisplayValue('25');
        fireEvent.change(sizeInput, { target: { value: '30' } });
        fireEvent.click(screen.getByRole('button', { name: 'audit.save_settings' }));

        const notice = (await screen.findByText('audit.settings_saved_notice')).closest('[data-tone]');
        expect(notice).toHaveAttribute('data-tone', 'success');
        expect(notice).toHaveAttribute('role', 'status');

        fireEvent.change(screen.getByDisplayValue('30'), { target: { value: '31' } });
        expect(screen.queryByText('audit.settings_saved_notice')).not.toBeInTheDocument();
    });

    it('retains the unfiltered event vocabulary when the selected filter has no rows', async () => {
        getAuditLogsMock.mockImplementation((params?: { event_type?: string }) => Promise.resolve(
            params?.event_type
                ? { ...auditLogsPayload(), entries: [] }
                : auditLogsPayload(),
        ));
        renderAuditLogsPanel();

        await screen.findAllByText('audit.events.user_update');
        fireEvent.change(screen.getByLabelText('audit.all_events'), { target: { value: 'user_update' } });

        await waitFor(() => {
            expect(getAuditLogsMock).toHaveBeenCalledWith({ lines: 100, event_type: 'user_update' });
        });
        expect(screen.getByRole('option', { name: 'audit.events.risk_create' })).toBeInTheDocument();
    });

    it('issues only a single audit log query when unfiltered on initial load and manual refresh', async () => {
        renderAuditLogsPanel();

        expect(await screen.findAllByText('audit.events.user_update')).not.toHaveLength(0);
        expect(screen.getByRole('option', { name: 'audit.events.risk_create' })).toBeInTheDocument();
        expect(getAuditLogsMock).toHaveBeenCalledTimes(1);
        expect(getAuditLogsMock).toHaveBeenCalledWith({ lines: 100, event_type: undefined });

        const refreshButton = screen.getByRole('button', { name: 'console.manual_refresh' });
        await waitFor(() => expect(refreshButton).not.toBeDisabled());
        fireEvent.click(refreshButton);

        await waitFor(() => expect(getAuditLogsMock).toHaveBeenCalledTimes(2));
        expect(getAuditLogsMock).toHaveBeenLastCalledWith({ lines: 100, event_type: undefined });
    });

    it('keeps the unfiltered vocabulary when the filtered event-vocabulary request fails', async () => {
        renderAuditLogsPanel();
        expect(await screen.findByRole('option', { name: 'audit.events.risk_create' })).toBeInTheDocument();

        getAuditLogsMock.mockImplementation((params?: { event_type?: string }) => (
            params?.event_type
                ? Promise.resolve({
                    ...auditLogsPayload(),
                    entries: [{
                        ...auditLogsPayload().entries[0],
                        timestamp: '2026-04-25T12:00:00Z',
                    }],
                })
                : Promise.reject(new Error('event vocabulary unavailable'))
        ));
        fireEvent.change(screen.getByLabelText('audit.all_events'), { target: { value: 'user_update' } });

        expect(await screen.findByText('formatted:2026-04-25T12:00:00Z')).toBeInTheDocument();
        expect(screen.getByRole('option', { name: 'audit.events.risk_create' })).toBeInTheDocument();
        expect(screen.getByRole('option', { name: 'audit.events.user_update' })).toBeInTheDocument();
    });

    it('replaces the old vocabulary with same-window fallback rows when the lines window changes while filtered', async () => {
        renderAuditLogsPanel();
        expect(await screen.findByRole('option', { name: 'audit.events.risk_create' })).toBeInTheDocument();

        fireEvent.change(screen.getByLabelText('audit.all_events'), { target: { value: 'user_update' } });
        await waitFor(() => {
            expect(getAuditLogsMock).toHaveBeenCalledWith({ lines: 100, event_type: 'user_update' });
        });

        getAuditLogsMock.mockImplementation((params?: { lines?: number; event_type?: string }) => (
            params?.event_type
                ? Promise.resolve({
                    ...auditLogsPayload(),
                    entries: [{ ...auditLogsPayload().entries[0], event: 'control_update' }],
                })
                : Promise.reject(new Error('new vocabulary unavailable'))
        ));
        fireEvent.change(screen.getByLabelText('audit.last_n: 100'), { target: { value: '50' } });

        await waitFor(() => {
            expect(getAuditLogsMock).toHaveBeenCalledWith({ lines: 50, event_type: undefined });
            expect(getAuditLogsMock).toHaveBeenCalledWith({ lines: 50, event_type: 'user_update' });
        });
        expect(await screen.findByRole('option', { name: 'audit.events.control_update' })).toBeInTheDocument();
        expect(screen.queryByRole('option', { name: 'audit.events.risk_create' })).not.toBeInTheDocument();
        expect(screen.queryByRole('option', { name: 'audit.events.user_update' })).not.toBeInTheDocument();
    });

    it('manual refresh updates both the loaded rows and their event vocabulary when filtered', async () => {
        renderAuditLogsPanel();
        await screen.findAllByText('audit.events.user_update');
        fireEvent.change(screen.getByLabelText('audit.all_events'), { target: { value: 'user_update' } });
        await waitFor(() => {
            expect(getAuditLogsMock).toHaveBeenCalledWith({ lines: 100, event_type: 'user_update' });
        });
        const refreshButton = screen.getByRole('button', { name: 'console.manual_refresh' });
        await waitFor(() => expect(refreshButton).not.toBeDisabled());
        const callsBeforeRefresh = getAuditLogsMock.mock.calls.length;

        fireEvent.click(refreshButton);

        await waitFor(() => expect(getAuditLogsMock).toHaveBeenCalledTimes(callsBeforeRefresh + 2));
        expect(getAuditLogsMock.mock.calls.slice(-2).map(([params]): unknown => params)).toEqual([
            { lines: 100, event_type: 'user_update' },
            { lines: 100, event_type: undefined },
        ]);
    });

    it('keeps cached eventVocabulary synchronized when unfiltered audit logs refresh within staleTime', async () => {
        const queryClient = createTestQueryClient({
            defaultOptions: {
                queries: {
                    staleTime: 60_000,
                },
            },
        });
        let unfilteredVersion = 1;
        getAuditLogsMock.mockImplementation((params?: { event_type?: string }) => {
            const base = auditLogsPayload();
            const entries = unfilteredVersion === 1
                ? base.entries
                : [
                    ...base.entries,
                    {
                        ...base.entries[0],
                        timestamp: '2026-04-25T12:30:00Z',
                        event: 'role_update',
                        request_id: 'req-3',
                    },
                ];
            return Promise.resolve({
                ...base,
                entries: params?.event_type ? entries.filter((entry) => entry.event === params.event_type) : entries,
            });
        });

        renderWithQueryClient(<AuditLogsPanel />, { queryClient });

        expect(await screen.findByRole('option', { name: 'audit.events.risk_create' })).toBeInTheDocument();
        expect(screen.queryByRole('option', { name: 'audit.events.role_update' })).not.toBeInTheDocument();

        // Filter once to warm the eventVocabulary query cache, then clear filter back to unfiltered.
        fireEvent.change(screen.getByLabelText('audit.all_events'), { target: { value: 'user_update' } });
        await waitFor(() => expect(getAuditLogsMock).toHaveBeenCalledWith({ lines: 100, event_type: 'user_update' }));
        fireEvent.change(screen.getByLabelText('audit.all_events'), { target: { value: '' } });

        // Refresh unfiltered feed and receive a newly appeared event type.
        unfilteredVersion = 2;
        const refreshButton = screen.getByRole('button', { name: 'console.manual_refresh' });
        await waitFor(() => expect(refreshButton).not.toBeDisabled());
        fireEvent.click(refreshButton);

        expect(await screen.findByRole('option', { name: 'audit.events.role_update' })).toBeInTheDocument();

        // Filter again within the 60s staleTime window: the new event type must remain in eventVocabulary.
        fireEvent.change(screen.getByLabelText('audit.all_events'), { target: { value: 'user_update' } });
        expect(screen.getByRole('option', { name: 'audit.events.role_update' })).toBeInTheDocument();
        expect(screen.getByRole('option', { name: 'audit.events.risk_create' })).toBeInTheDocument();
    });

    it('mirrors fresh eventVocabulary into unfiltered audit logs cache and reflects vocabulary loading on Refresh', async () => {
        const queryClient = createTestQueryClient({
            defaultOptions: {
                queries: {
                    staleTime: 60_000,
                },
            },
        });
        let resolvePendingVocabulary: ((value: ReturnType<typeof auditLogsPayload>) => void) | null = null;
        let filteredRefreshCount = 0;

        getAuditLogsMock.mockImplementation((params?: { event_type?: string }) => {
            const base = auditLogsPayload();
            if (params?.event_type) {
                return Promise.resolve({
                    ...base,
                    entries: base.entries.filter((entry) => entry.event === params.event_type),
                });
            }
            if (filteredRefreshCount > 0) {
                return new Promise<ReturnType<typeof auditLogsPayload>>((resolve) => {
                    resolvePendingVocabulary = resolve;
                });
            }
            return Promise.resolve(base);
        });

        renderWithQueryClient(<AuditLogsPanel />, { queryClient });

        expect(await screen.findAllByText('audit.events.user_update')).not.toHaveLength(0);
        fireEvent.change(screen.getByLabelText('audit.all_events'), { target: { value: 'user_update' } });
        await waitFor(() => expect(getAuditLogsMock).toHaveBeenCalledWith({ lines: 100, event_type: 'user_update' }));

        const refreshButton = screen.getByRole('button', { name: 'console.manual_refresh' });
        await waitFor(() => expect(refreshButton).not.toBeDisabled());

        // Trigger manual refresh while filtered: filtered logs resolve immediately, vocabulary stays in flight.
        filteredRefreshCount = 1;
        fireEvent.click(refreshButton);

        await waitFor(() => expect(resolvePendingVocabulary).not.toBeNull());
        expect(refreshButton).toBeDisabled();
        expect(refreshButton).toHaveAttribute('aria-busy', 'true');

        const freshUnfiltered = {
            ...auditLogsPayload(),
            entries: [
                ...auditLogsPayload().entries,
                {
                    ...auditLogsPayload().entries[0],
                    timestamp: '2026-04-25T13:45:00Z',
                    event: 'role_update',
                    request_id: 'req-9',
                },
            ],
        };
        resolvePendingVocabulary!(freshUnfiltered);

        await waitFor(() => expect(refreshButton).not.toBeDisabled());
        expect(screen.getByRole('option', { name: 'audit.events.role_update' })).toBeInTheDocument();

        // Clearing the filter within the 60s staleTime window immediately renders the mirrored fresh entries.
        fireEvent.change(screen.getByLabelText('audit.all_events'), { target: { value: '' } });
        expect(await screen.findByText('formatted:2026-04-25T13:45:00Z')).toBeInTheDocument();
    });

    it('resolves audit actor names through the user lookup', async () => {
        renderAuditLogsPanel();

        expect(await screen.findByText('Ada Lovelace')).toBeInTheDocument();
        expect(getLookupUsersMock).toHaveBeenCalledWith({
            ids: [7],
            include_inactive: true,
        });
        expect(screen.queryByText('USR-7')).not.toBeInTheDocument();
    });

    it('falls back to Unknown user when an audit actor cannot be resolved', async () => {
        getLookupUsersMock.mockResolvedValueOnce([]);

        renderAuditLogsPanel();

        expect(await screen.findByText('common:fallbacks.unknown_user')).toBeInTheDocument();
        expect(screen.queryByText('USR-7')).not.toBeInTheDocument();
    });

    it('exports CSV and JSON from the loaded audit log entries without refetching', async () => {
        const clickMock = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);

        renderAuditLogsPanel();

        await screen.findAllByText('audit.events.user_update');
        fireEvent.click(screen.getByRole('button', { name: 'CSV' }));
        fireEvent.click(screen.getByRole('button', { name: 'JSON' }));

        expect(createObjectURLMock).toHaveBeenCalledTimes(2);
        expect(createObjectURLMock).toHaveBeenNthCalledWith(1, expect.any(Blob));
        expect(createObjectURLMock).toHaveBeenNthCalledWith(2, expect.any(Blob));
        expect(clickMock).toHaveBeenCalledTimes(2);
        expect(getAuditLogsMock).toHaveBeenCalledTimes(1);
        clickMock.mockRestore();
    });

    it('does not export empty loaded audit log payloads', async () => {
        getAuditLogsMock.mockResolvedValue({
            entries: [],
            total_lines: 0,
            file_path: '/tmp/audit.log',
        });
        const clickMock = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);

        renderAuditLogsPanel();

        await screen.findByText('audit.event_feed');
        fireEvent.click(screen.getByRole('button', { name: 'CSV' }));
        fireEvent.click(screen.getByRole('button', { name: 'JSON' }));

        expect(createObjectURLMock).not.toHaveBeenCalled();
        expect(clickMock).not.toHaveBeenCalled();
        clickMock.mockRestore();
    });

    it('hides audit export and log config save actions when admin capabilities are missing', async () => {
        getCapabilitiesMock.mockResolvedValueOnce({});

        renderAuditLogsPanel();

        await screen.findAllByText('audit.events.user_update');
        await waitFor(() => {
            expect(screen.queryByRole('button', { name: 'CSV' })).not.toBeInTheDocument();
            expect(screen.queryByRole('button', { name: 'JSON' })).not.toBeInTheDocument();
            expect(screen.queryByRole('button', { name: 'audit.save_settings' })).not.toBeInTheDocument();
        });
    });

    it('shows a translated, announced log config save error without backend text', async () => {
        updateLogConfigMock.mockRejectedValueOnce(new ApiClientError({
            status: 400,
            code: 'REQUEST_FAILED',
            messageKey: 'errorKeys.request_failed',
            rawMessage: 'Invalid log settings',
        }));

        renderAuditLogsPanel();

        const sizeInput = await screen.findByDisplayValue('25');
        fireEvent.change(sizeInput, { target: { value: '30' } });
        fireEvent.click(screen.getByRole('button', { name: 'audit.save_settings' }));

        // GAP-C-12: the error key is translated and announced; backend text is never rendered.
        expect(await screen.findByRole('alert')).toHaveTextContent('request_failed');
        expect(screen.queryByText('Invalid log settings')).not.toBeInTheDocument();
    });
});
