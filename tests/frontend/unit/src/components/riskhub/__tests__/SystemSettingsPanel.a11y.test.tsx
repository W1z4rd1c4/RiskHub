import type * as TestModule0 from '@/i18n/hooks';
import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, userEvent, waitFor } from '@test/render';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { SystemSettingsPanel } from '@/components/riskhub/SystemSettingsPanel';
import { FeedbackProvider } from '@/contexts/FeedbackContext';
import type { GlobalConfig } from '@/services/riskHubApi';
import { riskHubApi } from '@/services/riskHubApi';
import { createTestQueryClient } from '@test/queryClient';

/**
 * DS-04 / NEW-V1-04 (Phase 0): the boolean setting is a named `switch` with
 * state, value inputs are labelled by their setting name, and each Save button
 * says which setting it saves.
 */

vi.mock('@/i18n/hooks', async (importOriginal) => ({
    // `useFormat` stays real: PG-38 number grouping follows the UI language (en in tests).
    ...(await importOriginal<typeof TestModule0>()),
    useTranslation: () => ({
        t: (key: string, options?: { name?: string }) => (options?.name ? `${key}:${options.name}` : key),
    }),
}));

vi.mock('@/services/riskHubApi', () => ({
    riskHubApi: {
        getAllConfig: vi.fn(),
        getCapabilities: vi.fn(),
        updateConfig: vi.fn(),
    },
}));

vi.mock('@/services/apiClient', () => ({
    apiClient: { toUiMessageKey: () => 'unknown' },
}));

function config(overrides: Partial<GlobalConfig>): GlobalConfig {
    return {
        id: 1,
        key: 'k',
        value: '',
        value_type: 'str',
        category: 'approvals',
        display_name: 'Setting',
        description: null,
        min_value: null,
        max_value: null,
        is_editable: true,
        updated_at: '2026-09-01T00:00:00Z',
        updated_by_name: null,
        ...overrides,
    };
}

function renderPanel({ canUpdate = true } = {}) {
    vi.mocked(riskHubApi.getCapabilities).mockResolvedValue({
        system_settings: { can_update: canUpdate },
    } as never);
    vi.mocked(riskHubApi.getAllConfig).mockResolvedValue({
        approvals: [
            config({
                id: 1,
                key: 'require_dual_approval',
                value: 'false',
                value_type: 'bool',
                display_name: 'Require dual approval',
                description: 'Two approvers for privileged changes.',
            }),
            config({ id: 2, key: 'approval_sla_days', value: '5', value_type: 'int', display_name: 'Approval SLA days' }),
            config({ id: 4, key: 'approval_amount_limit', value: '10000000', value_type: 'int', display_name: 'Approval amount limit' }),
            config({ id: 3, key: 'approval_mailbox', value: 'risk@example.test', display_name: 'Approval mailbox' }),
        ],
    });
    const queryClient = createTestQueryClient();
    render(
        <QueryClientProvider client={queryClient}>
            <FeedbackProvider>
                <SystemSettingsPanel />
            </FeedbackProvider>
        </QueryClientProvider>,
    );
}

describe('SystemSettingsPanel accessibility (DS-04)', () => {
    beforeEach(() => {
        vi.clearAllMocks();
    });

    it('renders the boolean setting as a named switch with on/off state', async () => {
        const user = userEvent.setup({ delay: null });
        renderPanel();

        const toggle = await screen.findByRole('switch', { name: 'Require dual approval' });
        expect(toggle).toHaveAttribute('type', 'button');
        expect(toggle).toHaveAttribute('aria-checked', 'false');
        expect(toggle).toHaveAccessibleDescription('Two approvers for privileged changes.');
        expect(toggle.className).toContain('focus-ring');

        toggle.focus();
        await user.keyboard(' ');
        expect(toggle).toHaveAttribute('aria-checked', 'true');
        await user.keyboard('{Enter}');
        expect(toggle).toHaveAttribute('aria-checked', 'false');
    });

    it('renders a settings load failure as an error with retry (DS-17, GAP-C-11)', async () => {
        const user = userEvent.setup({ delay: null });
        vi.mocked(riskHubApi.getCapabilities).mockResolvedValue({ system_settings: { can_update: true } } as never);
        vi.mocked(riskHubApi.getAllConfig)
            .mockRejectedValueOnce(new Error('offline'))
            .mockResolvedValueOnce({ approvals: [config({ id: 2, key: 'approval_sla_days', value: '5', value_type: 'int', display_name: 'Approval SLA days' })] });
        render(
            <QueryClientProvider client={createTestQueryClient()}>
                <FeedbackProvider>
                    <SystemSettingsPanel />
                </FeedbackProvider>
            </QueryClientProvider>,
        );

        const alert = await screen.findByRole('alert');
        expect(alert).toHaveTextContent('admin:errors.failed_to_load_settings');

        await user.click(screen.getByRole('button', { name: 'actions.retry' }));
        expect(await screen.findByRole('textbox', { name: 'Approval SLA days' })).toHaveValue('5');
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
        expect(riskHubApi.getAllConfig).toHaveBeenCalledTimes(2);
    });

    it('labels value inputs with their setting names', async () => {
        renderPanel();

        expect(await screen.findByRole('textbox', { name: 'Approval SLA days' })).toHaveValue('5');
        expect(screen.getByRole('textbox', { name: 'Approval mailbox' })).toHaveValue('risk@example.test');
    });

    it('groups integer digits in the UI language and saves the raw number (PG-38)', async () => {
        const user = userEvent.setup({ delay: null });
        vi.mocked(riskHubApi.updateConfig).mockResolvedValue({} as never);
        renderPanel();

        const limit = await screen.findByRole('textbox', { name: 'Approval amount limit' });
        expect(limit).toHaveValue('10,000,000');
        await user.type(limit, '0');
        expect(limit).toHaveValue('100,000,000');
        await user.click(screen.getByRole('button', { name: 'admin:system_settings.save_named:Approval amount limit' }));

        await waitFor(() => {
            expect(riskHubApi.updateConfig).toHaveBeenCalledWith('approval_amount_limit', '100000000');
        });
    });

    it('names each Save button after its setting and saves that setting', async () => {
        const user = userEvent.setup({ delay: null });
        vi.mocked(riskHubApi.updateConfig).mockResolvedValue({} as never);
        renderPanel();

        await user.click(await screen.findByRole('switch', { name: 'Require dual approval' }));
        const mailbox = screen.getByRole('textbox', { name: 'Approval mailbox' });
        await user.clear(mailbox);
        await user.type(mailbox, 'ops@example.test');

        const saveToggle = screen.getByRole('button', { name: 'admin:system_settings.save_named:Require dual approval' });
        expect(screen.getByRole('button', { name: 'admin:system_settings.save_named:Approval mailbox' })).toHaveAttribute('type', 'button');
        await user.click(saveToggle);

        await waitFor(() => {
            expect(riskHubApi.updateConfig).toHaveBeenCalledWith('require_dual_approval', 'true');
        });
        // D9 / GAP-B-10: the save outcome is a success toast naming the setting.
        const toast = (await screen.findByText('common:success.saved')).closest('li');
        expect(toast).toHaveAttribute('data-tone', 'success');
        expect(toast).toHaveTextContent('Require dual approval');
    });

    it('describes a bounded setting with its allowed range through Field (DS-04 rewrite)', async () => {
        vi.mocked(riskHubApi.getCapabilities).mockResolvedValue({ system_settings: { can_update: true } } as never);
        vi.mocked(riskHubApi.getAllConfig).mockResolvedValue({
            approvals: [config({ id: 2, key: 'approval_sla_days', value: '5', value_type: 'int', display_name: 'Approval SLA days', min_value: 1, max_value: 30 })],
        });
        render(
            <QueryClientProvider client={createTestQueryClient()}>
                <FeedbackProvider>
                    <SystemSettingsPanel />
                </FeedbackProvider>
            </QueryClientProvider>,
        );

        const input = await screen.findByRole('textbox', { name: 'Approval SLA days' });
        expect(input).toHaveAccessibleDescription('admin:system_settings.range');
        expect(screen.getByText('Approval SLA days').tagName).toBe('LABEL');
    });

    it('announces a failed save next to the setting and keeps the edit (AX-05)', async () => {
        const user = userEvent.setup({ delay: null });
        vi.mocked(riskHubApi.updateConfig).mockRejectedValue(new Error('offline'));
        renderPanel();

        const mailbox = await screen.findByRole('textbox', { name: 'Approval mailbox' });
        await user.clear(mailbox);
        await user.type(mailbox, 'ops@example.test');
        await user.click(screen.getByRole('button', { name: 'admin:system_settings.save_named:Approval mailbox' }));

        expect(await screen.findByRole('alert')).toHaveTextContent('unknown');
        expect(mailbox).toHaveValue('ops@example.test');
        expect(screen.getByRole('button', { name: 'admin:system_settings.save_named:Approval mailbox' })).toBeEnabled();
    });

    it('keeps the switch disabled without update capability', async () => {
        renderPanel({ canUpdate: false });

        const toggle = await screen.findByRole('switch', { name: 'Require dual approval' });
        await waitFor(() => {
            expect(riskHubApi.getCapabilities).toHaveBeenCalled();
        });
        expect(toggle).toBeDisabled();
        expect(toggle).toHaveAttribute('aria-checked', 'false');
    });
});

it.each(['medium_risk_min_net_score', 'high_risk_min_net_score', 'critical_risk_min_net_score'])('refreshes warmed public thresholds and overview after %s succeeds', async (key) => {
    vi.mocked(riskHubApi.getCapabilities).mockResolvedValue({system_settings:{can_update:true}} as never);
    vi.mocked(riskHubApi.getAllConfig).mockResolvedValue({risk_thresholds:[config({key,value:'12',display_name:'Configured threshold'})]});
    vi.mocked(riskHubApi.updateConfig).mockResolvedValue({} as never);
    const queryClient = createTestQueryClient();
    queryClient.setQueryData(['riskHub','thresholds','public'], {high:12});
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
    render(<QueryClientProvider client={queryClient}><FeedbackProvider><SystemSettingsPanel/></FeedbackProvider></QueryClientProvider>);
    const input=await screen.findByRole('textbox',{name:'Configured threshold'});
    await userEvent.clear(input); await userEvent.type(input,'13');
    await userEvent.click(screen.getByRole('button',{name:'admin:system_settings.save_named:Configured threshold'}));
    await waitFor(()=>expect(invalidate).toHaveBeenCalledWith({queryKey:['dashboardOverview']}));
    expect(invalidate).toHaveBeenCalledWith({queryKey: ['dashboardCommitteeSummary']});
    expect(invalidate).toHaveBeenCalledWith({queryKey: ['ictRegister', 'committee']});
    expect(invalidate).toHaveBeenCalledWith({queryKey: ['riskHub','thresholds','public']});
});

it.each([false,true])('does not invalidate capability populations for failed threshold/unrelated success (failure=%s)', async (failure) => {
    const key=failure?'critical_risk_min_net_score':'approval_sla_days';
    vi.mocked(riskHubApi.getCapabilities).mockResolvedValue({system_settings:{can_update:true}} as never);
    vi.mocked(riskHubApi.getAllConfig).mockResolvedValue({risk_thresholds:[config({key,value:'12',display_name:'Bounded setting'})]});
    if(failure) vi.mocked(riskHubApi.updateConfig).mockRejectedValue(new Error('rejected'));
    else vi.mocked(riskHubApi.updateConfig).mockResolvedValue({} as never);
    const queryClient=createTestQueryClient();
    const invalidate=vi.spyOn(queryClient,'invalidateQueries');
    render(<QueryClientProvider client={queryClient}><FeedbackProvider><SystemSettingsPanel/></FeedbackProvider></QueryClientProvider>);
    const input=await screen.findByRole('textbox',{name:'Bounded setting'});
    await userEvent.clear(input); await userEvent.type(input,'13');
    await userEvent.click(screen.getByRole('button',{name:'admin:system_settings.save_named:Bounded setting'}));
    if(failure) await screen.findByRole('alert');
    else await waitFor(()=>expect(invalidate).toHaveBeenCalled());
    expect(invalidate).not.toHaveBeenCalledWith({queryKey:['dashboardOverview']});
    expect(invalidate).not.toHaveBeenCalledWith({queryKey:['dashboardCommitteeSummary']});
    expect(invalidate).not.toHaveBeenCalledWith({queryKey:['ictRegister','committee']});
    expect(invalidate).not.toHaveBeenCalledWith({queryKey:['riskHub','thresholds','public']});
    if(failure) expect(invalidate).not.toHaveBeenCalled();
    expect(input).toHaveValue('13');
});

describe('SystemSettingsPanel state and save hygiene', () => {
    beforeEach(() => {
        vi.clearAllMocks();
    });

    it('syncs untouched local inputs when refetched server config updates without showing a stale Save button', async () => {
        vi.mocked(riskHubApi.getCapabilities).mockResolvedValue({ system_settings: { can_update: true } } as never);
        vi.mocked(riskHubApi.getAllConfig)
            .mockResolvedValueOnce({
                approvals: [config({ id: 2, key: 'approval_sla_days', value: '5', value_type: 'int', display_name: 'Approval SLA days' })],
            })
            .mockResolvedValueOnce({
                approvals: [config({ id: 2, key: 'approval_sla_days', value: '12', value_type: 'int', display_name: 'Approval SLA days' })],
            });
        const queryClient = createTestQueryClient();
        render(
            <QueryClientProvider client={queryClient}>
                <FeedbackProvider>
                    <SystemSettingsPanel />
                </FeedbackProvider>
            </QueryClientProvider>,
        );

        const { riskHubKeys } = await import('@/lib/queryKeys');
        const input = await screen.findByRole('textbox', { name: 'Approval SLA days' });
        expect(input).toHaveValue('5');

        await queryClient.invalidateQueries({ queryKey: riskHubKeys.globalConfig() });

        await waitFor(() => expect(input).toHaveValue('12'));
        expect(screen.queryByRole('button', { name: 'admin:system_settings.save_named:Approval SLA days' })).not.toBeInTheDocument();
    });

    it('renders cleared integer inputs as empty and disables Save until digits are entered', async () => {
        const user = userEvent.setup({ delay: null });
        renderPanel();

        const slaInput = await screen.findByRole('textbox', { name: 'Approval SLA days' });
        await user.clear(slaInput);

        expect(slaInput).toHaveValue('');
        const saveButton = screen.getByRole('button', { name: 'admin:system_settings.save_named:Approval SLA days' });
        expect(saveButton).toBeDisabled();
        expect(riskHubApi.updateConfig).not.toHaveBeenCalled();

        await user.type(slaInput, '9');
        expect(slaInput).toHaveValue('9');
        expect(saveButton).toBeEnabled();
    });

    it('clears a stale save error alert once the user edits the setting', async () => {
        const user = userEvent.setup({ delay: null });
        vi.mocked(riskHubApi.updateConfig).mockRejectedValueOnce(new Error('invalid'));
        renderPanel();

        const mailbox = await screen.findByRole('textbox', { name: 'Approval mailbox' });
        await user.clear(mailbox);
        await user.type(mailbox, 'bad@example.test');
        await user.click(screen.getByRole('button', { name: 'admin:system_settings.save_named:Approval mailbox' }));

        expect(await screen.findByRole('alert')).toHaveTextContent('unknown');

        await user.type(mailbox, '.cz');
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    it('disables the input while saving is in flight and handles unmount before settlement safely', async () => {
        const user = userEvent.setup({ delay: null });
        let rejectSave!: (reason?: unknown) => void;
        vi.mocked(riskHubApi.getCapabilities).mockResolvedValue({ system_settings: { can_update: true } } as never);
        vi.mocked(riskHubApi.getAllConfig).mockResolvedValue({
            approvals: [config({ id: 3, key: 'approval_mailbox', value: 'risk@example.test', display_name: 'Approval mailbox' })],
        });
        vi.mocked(riskHubApi.updateConfig).mockImplementation(
            () => new Promise((_, reject) => { rejectSave = reject; }),
        );

        const view = render(
            <QueryClientProvider client={createTestQueryClient()}>
                <FeedbackProvider>
                    <SystemSettingsPanel />
                </FeedbackProvider>
            </QueryClientProvider>,
        );

        const mailbox = await screen.findByRole('textbox', { name: 'Approval mailbox' });
        await user.clear(mailbox);
        await user.type(mailbox, 'ops@example.test');
        await user.click(screen.getByRole('button', { name: 'admin:system_settings.save_named:Approval mailbox' }));

        expect(mailbox).toBeDisabled();
        view.unmount();
        rejectSave(new Error('unmounted'));
        await Promise.resolve();
    });

    it('resyncs the input to a server-normalized value when refetch runs inside onSave', async () => {
        const user = userEvent.setup({ delay: null });
        vi.mocked(riskHubApi.getCapabilities).mockResolvedValue({ system_settings: { can_update: true } } as never);
        vi.mocked(riskHubApi.getAllConfig)
            .mockResolvedValueOnce({
                approvals: [config({ id: 3, key: 'approval_mailbox', value: 'risk@example.test', display_name: 'Approval mailbox' })],
            })
            .mockResolvedValueOnce({
                approvals: [config({ id: 3, key: 'approval_mailbox', value: 'ops@example.test', display_name: 'Approval mailbox' })],
            });
        vi.mocked(riskHubApi.updateConfig).mockResolvedValueOnce({} as never);

        render(
            <QueryClientProvider client={createTestQueryClient()}>
                <FeedbackProvider>
                    <SystemSettingsPanel />
                </FeedbackProvider>
            </QueryClientProvider>,
        );

        const mailbox = await screen.findByRole('textbox', { name: 'Approval mailbox' });
        await user.clear(mailbox);
        await user.type(mailbox, '  OPS@example.test  ');
        await user.click(screen.getByRole('button', { name: 'admin:system_settings.save_named:Approval mailbox' }));

        await waitFor(() => {
            expect(riskHubApi.updateConfig).toHaveBeenCalledWith('approval_mailbox', '  OPS@example.test  ');
        });
        await waitFor(() => expect(mailbox).toHaveValue('ops@example.test'));
        expect(screen.queryByRole('button', { name: 'admin:system_settings.save_named:Approval mailbox' })).not.toBeInTheDocument();
    });

    it('resets lastSavedValueRef on failed save so a later refetch does not clobber the user draft', async () => {
        const user = userEvent.setup({ delay: null });
        vi.mocked(riskHubApi.getCapabilities).mockResolvedValue({ system_settings: { can_update: true } } as never);
        vi.mocked(riskHubApi.getAllConfig)
            .mockResolvedValueOnce({
                approvals: [config({ id: 3, key: 'approval_mailbox', value: 'risk@example.test', display_name: 'Approval mailbox' })],
            })
            .mockResolvedValueOnce({
                approvals: [config({ id: 3, key: 'approval_mailbox', value: 'other@example.test', display_name: 'Approval mailbox' })],
            });
        vi.mocked(riskHubApi.updateConfig).mockRejectedValueOnce(new Error('invalid'));

        const queryClient = createTestQueryClient();
        render(
            <QueryClientProvider client={queryClient}>
                <FeedbackProvider>
                    <SystemSettingsPanel />
                </FeedbackProvider>
            </QueryClientProvider>,
        );

        const mailbox = await screen.findByRole('textbox', { name: 'Approval mailbox' });
        await user.clear(mailbox);
        await user.type(mailbox, 'draft@example.test');
        await user.click(screen.getByRole('button', { name: 'admin:system_settings.save_named:Approval mailbox' }));
        expect(await screen.findByRole('alert')).toHaveTextContent('unknown');

        const { riskHubKeys } = await import('@/lib/queryKeys');
        await queryClient.invalidateQueries({ queryKey: riskHubKeys.globalConfig() });
        await waitFor(() => expect(riskHubApi.getAllConfig).toHaveBeenCalledTimes(2));

        expect(mailbox).toHaveValue('draft@example.test');
        expect(screen.getByRole('button', { name: 'admin:system_settings.save_named:Approval mailbox' })).toBeEnabled();
    });

    it('preserves 22+ digit pasted integer strings without scientific-notation corruption', async () => {
        const user = userEvent.setup({ delay: null });
        vi.mocked(riskHubApi.updateConfig).mockResolvedValueOnce({} as never);
        renderPanel();

        const limit = await screen.findByRole<HTMLInputElement>('textbox', { name: 'Approval amount limit' });
        await user.clear(limit);
        await user.click(limit);
        await user.paste('001234567890123456789012');

        expect(limit).toHaveValue('1234567890123456789012');
        expect(limit.value).not.toMatch(/e\+/i);

        await user.click(screen.getByRole('button', { name: 'admin:system_settings.save_named:Approval amount limit' }));
        await waitFor(() => {
            expect(riskHubApi.updateConfig).toHaveBeenCalledWith('approval_amount_limit', '1234567890123456789012');
        });
    });

    it('preserves user draft when a background refetch lands while a failing save is in flight', async () => {
        const user = userEvent.setup({ delay: null });
        let rejectSave!: (reason?: unknown) => void;
        vi.mocked(riskHubApi.getCapabilities).mockResolvedValue({ system_settings: { can_update: true } } as never);
        vi.mocked(riskHubApi.getAllConfig)
            .mockResolvedValueOnce({
                approvals: [config({ id: 3, key: 'approval_mailbox', value: 'A', display_name: 'Approval mailbox' })],
            })
            .mockResolvedValueOnce({
                approvals: [config({ id: 3, key: 'approval_mailbox', value: 'C', display_name: 'Approval mailbox' })],
            });
        vi.mocked(riskHubApi.updateConfig).mockImplementationOnce(
            () => new Promise((_, reject) => { rejectSave = reject; }),
        );

        const queryClient = createTestQueryClient();
        render(
            <QueryClientProvider client={queryClient}>
                <FeedbackProvider>
                    <SystemSettingsPanel />
                </FeedbackProvider>
            </QueryClientProvider>,
        );

        const mailbox = await screen.findByRole('textbox', { name: 'Approval mailbox' });
        await user.clear(mailbox);
        await user.type(mailbox, 'B');
        await user.click(screen.getByRole('button', { name: 'admin:system_settings.save_named:Approval mailbox' }));
        expect(mailbox).toBeDisabled();

        // Background refetch resolves with 'C' while updateConfig('approval_mailbox', 'B') is still in flight.
        const { riskHubKeys } = await import('@/lib/queryKeys');
        await queryClient.invalidateQueries({ queryKey: riskHubKeys.globalConfig() });
        await waitFor(() => expect(riskHubApi.getAllConfig).toHaveBeenCalledTimes(2));
        expect(mailbox).toHaveValue('B');

        // Now the in-flight save rejects: draft 'B' must remain intact with Save enabled.
        rejectSave(new Error('validation failed'));
        expect(await screen.findByRole('alert')).toHaveTextContent('unknown');
        expect(mailbox).toHaveValue('B');
        expect(screen.getByRole('button', { name: 'admin:system_settings.save_named:Approval mailbox' })).toBeEnabled();
    });

    it('resyncs the input and hides Save when server normalization returns the prior syncedServerValue', async () => {
        const user = userEvent.setup({ delay: null });
        const canonical = config({
            id: 3,
            key: 'approval_mailbox',
            value: 'ops@example.test',
            display_name: 'Approval mailbox',
        });
        vi.mocked(riskHubApi.getCapabilities).mockResolvedValue({ system_settings: { can_update: true } } as never);
        vi.mocked(riskHubApi.getAllConfig).mockResolvedValue({ approvals: [canonical] });
        vi.mocked(riskHubApi.updateConfig).mockResolvedValueOnce(canonical);

        render(
            <QueryClientProvider client={createTestQueryClient()}>
                <FeedbackProvider>
                    <SystemSettingsPanel />
                </FeedbackProvider>
            </QueryClientProvider>,
        );

        const mailbox = await screen.findByRole('textbox', { name: 'Approval mailbox' });
        expect(mailbox).toHaveValue('ops@example.test');
        await user.clear(mailbox);
        await user.type(mailbox, '  OPS@example.test  ');
        await user.click(screen.getByRole('button', { name: 'admin:system_settings.save_named:Approval mailbox' }));

        await waitFor(() => {
            expect(riskHubApi.updateConfig).toHaveBeenCalledWith('approval_mailbox', '  OPS@example.test  ');
        });
        await waitFor(() => expect(mailbox).toHaveValue('ops@example.test'));
        expect(screen.queryByRole('button', { name: 'admin:system_settings.save_named:Approval mailbox' })).not.toBeInTheDocument();
    });
});
