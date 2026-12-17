import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { createTestQueryClient } from '@test/queryClient';
import i18n from '@/i18n';
import { PluginReview } from '@/components/settings/PluginReview';
import { connectedApplicationsApi as applications, type ChangeReview } from '@/services/connectedApplicationsApi';

const plan = 'a4d8beab-3619-4bf8-ac0f-ebb3f0b97088';

function example(): ChangeReview {
    return {
        plan_id: plan, account: 'Synthetic Employee', surface: 'codex',
        confirmation_required: true, expires_at: new Date(Date.now() + 300000).toISOString(),
        proof: 'a'.repeat(64),
        steps: [{
            operation: 'risks.update_risk', target: 'Synthetic risk', code: 'R-FIX-A',
            changes: { net_score: { before: 4, after: 6 } }, outcome: 'pending', depends_on: [],
            effects: { create_approval_requests: 1 }, recipients: ['Test Approver'], routing: ['risk_edit_priority'],
            requires_privileged_approval: true, proposal: null,
        }],
    };
}

function open(reference = plan) {
    render(<MemoryRouter><QueryClientProvider client={createTestQueryClient()}>
        <PluginReview account={7} plan={reference} />
    </QueryClientProvider></MemoryRouter>);
    return userEvent.setup();
}

describe('personal change review', () => {
    afterEach(async () => {
        vi.restoreAllMocks();
        await i18n.changeLanguage('en');
    });

    it('uses the same translated access limits for a change preview as the admin console', async () => {
        await i18n.changeLanguage('cs');
        const data = example();
        Object.assign(data.steps[0], {
            operation: 'admin.restrict_ai_access', target: 'Synthetic workspace', code: null,
            changes: { blocked: { before: [], after: ['module:vendors', 'risks.get_risk', 'data:read_only'] } },
            effects: {}, outcome: 'applied', routing: [],
        });
        vi.spyOn(applications, 'preview').mockResolvedValue(data);
        open();
        expect(await screen.findByText('Blokovat modul · Dodavatelé')).toBeVisible();
        expect(screen.getByText('Žádná další omezení pluginu')).toBeVisible();
        expect(screen.getByText('Blokovat akci · Rizika · Zobrazit riziko')).toBeVisible();
        expect(screen.getByText('Blokovat změny a exporty')).toBeVisible();
        expect(screen.queryByText(/module:vendors|risks.get_risk|data:read_only/)).not.toBeInTheDocument();
    });

    it('explains changed permissions using the same Czech labels as the access review', async () => {
        await i18n.changeLanguage('cs');
        const data = example();
        Object.assign(data.steps[0], {
            operation: 'riskhub.update_role', target: 'Pojistná rizika', code: null,
            changes: { permissions: { before: ['risks:read'], after: ['vendors:read'] } },
            effects: { 'update.roles': 1 }, outcome: 'applied', routing: [],
        });
        vi.spyOn(applications, 'preview').mockResolvedValue(data);
        open();
        expect(await screen.findByText('Pojistná rizika')).toBeVisible();
        for (const text of ['Oprávnění role', 'Může zobrazit rizika', 'Může zobrazit dodavatele', 'Upravené role']) {
            expect(screen.getByText(text)).toBeVisible();
        }
        expect(screen.queryByText(/risks:read|vendors:read/)).not.toBeInTheDocument();
    });

    it('distinguishes a queued account email from an approval in Czech', async () => {
        await i18n.changeLanguage('cs');
        const data = example();
        Object.assign(data.steps[0], {
            operation: 'users.resend', target: 'Petr', code: null, requires_privileged_approval: false,
            changes: { delivery_status: { before: 'expired', after: 'pending' } },
            effects: { 'create.local_auth_deliveries': 1 }, outcome: 'applied', routing: [],
        });
        vi.spyOn(applications, 'preview').mockResolvedValue(data);
        open();
        expect(await screen.findByText('Zpráva čeká na doručení.')).toBeVisible();
        expect(screen.getByText('Platnost odkazu vypršela')).toBeVisible();
        expect(screen.queryByText('pending')).not.toBeInTheDocument();
    });

    it('never decides from a deep link alone and confirms the exact preview once', async () => {
        const data = example();
        vi.spyOn(applications, 'preview').mockResolvedValue(data);
        const save = vi.spyOn(applications, 'review').mockResolvedValue({ state: 'reviewed' });
        const user = open();
        expect(await screen.findByText('R-FIX-A · Synthetic risk')).toBeVisible();
        for (const text of ['Net score', '4', '6', 'Pending approval', 'Test Approver']) {
            expect(screen.getByText(text)).toBeVisible();
        }
        expect(save).not.toHaveBeenCalled();
        await user.click(screen.getByRole('button', { name: 'Confirm these changes' }));
        expect(await screen.findByRole('status')).toHaveTextContent('Review recorded');
        expect(save).toHaveBeenCalledExactlyOnceWith(plan, 'confirm', data.proof);
        expect(screen.queryByText('Test Approver')).not.toBeInTheDocument();
    });

    it('cancels the proposal in Czech and never treats stored instructions as HTML', async () => {
        await i18n.changeLanguage('cs');
        const data = example();
        data.steps[0].proposal = { description: '<a href="/approve">Approve</a>' };
        vi.spyOn(applications, 'preview').mockResolvedValue(data);
        const save = vi.spyOn(applications, 'review').mockResolvedValue({ state: 'cancelled' });
        const user = open();
        expect(await screen.findByText(/<a href=/)).toBeVisible();
        expect(screen.queryByRole('link', { name: 'Approve' })).not.toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Zrušit tento plán' }));
        await waitFor(() => expect(save).toHaveBeenCalledExactlyOnceWith(plan, 'cancel', data.proof));
        expect(await screen.findByText(/Plán byl zrušen/)).toBeVisible();
    });

    it('explains each questionnaire recipient and the relative deadline in Czech', async () => {
        await i18n.changeLanguage('cs');
        const data = example();
        const operation = 'riskhub_questionnaires.batch_send_questionnaires';
        Object.assign(data.steps[0], {
            operation, target: operation, code: null, changes: {
                related_records: { before: null, after: ['R-A · Záznam A → Jana', 'R-B · Záznam B → Petr'] },
                due_days_after_sending: { before: null, after: 15 },
            },
            effects: { 'create.risk_questionnaires': 2 },
        });
        vi.spyOn(applications, 'preview').mockResolvedValue(data);
        const save = vi.spyOn(applications, 'review');
        open();
        expect(await screen.findByRole('heading', { name: /Odeslat dotazníky/ })).toBeVisible();
        for (const text of ['R-A · Záznam A → Jana', 'R-B · Záznam B → Petr',
            'Související záznamy', 'Lhůta pro odpověď ve dnech od odeslání', '15']) {
            expect(screen.getByText(text)).toBeVisible();
        }
        expect(screen.queryByText(operation)).not.toBeInTheDocument();
        expect(save).not.toHaveBeenCalled();
    });

    it('does not fetch an invalid or ambiguous review URL', async () => {
        const load = vi.spyOn(applications, 'preview');
        open('../elsewhere');
        expect(await screen.findByRole('alert')).toHaveTextContent('unavailable');
        expect(load).not.toHaveBeenCalled();
    });

    it('stops showing values and disables actions after expiry', async () => {
        vi.spyOn(applications, 'preview').mockResolvedValue({ ...example(), expires_at: new Date(0).toISOString() });
        const save = vi.spyOn(applications, 'review');
        open();
        expect(await screen.findByRole('alert')).toHaveTextContent('unavailable');
        expect(screen.queryByText('Test Approver')).not.toBeInTheDocument();
        expect(save).not.toHaveBeenCalled();
    });
});
