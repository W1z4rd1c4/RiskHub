const { listForRisk } = vi.hoisted(() => ({ listForRisk: vi.fn() }));
import { act, renderHook, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { useRiskQuestionnairesTabData } from '@/components/risks/useRiskQuestionnairesTabData';
import type { RiskQuestionnaireListItem } from '@/types/riskQuestionnaire';

vi.mock('@/services/riskQuestionnairesApi', () => ({
    riskQuestionnairesApi: { listForRisk, get: vi.fn(), sendForRisk: vi.fn() },
}));

vi.mock('@/hooks/useFeedback', () => ({
    useFeedback: () => ({ success: vi.fn(), info: vi.fn(), warning: vi.fn(), error: vi.fn(), dismiss: vi.fn() }),
}));

function questionnaire(id: number, riskId: number): RiskQuestionnaireListItem {
    return {
        id, risk_id: riskId, assigned_to_user_id: 1, sent_by_user_id: 2, sent_by_user_name: `Sender ${id}`,
        status: 'sent', template_key: 'risk_owner_reassessment', template_version: 'v1',
        sent_at: '2026-08-01T00:00:00Z', due_at: '2026-09-01T00:00:00Z',
    };
}

describe('useRiskQuestionnairesTabData ownership', () => {
    it('never renders risk A rows or selection for risk B while B is loading', async () => {
        listForRisk.mockImplementation((riskId: number) => (
            riskId === 10 ? Promise.resolve([questionnaire(41, 10)]) : new Promise(() => undefined)
        ));
        const renders: Array<{ riskId: number; itemIds: number[]; openId: number | null; selectedId: number | null }> = [];
        const { result, rerender } = renderHook(({ riskId }: { riskId: number }) => {
            const data = useRiskQuestionnairesTabData({ canSend: false, riskId, t: (key: string) => key });
            renders.push({
                riskId, itemIds: data.items.map(({ id }) => id), openId: data.openItem?.id ?? null, selectedId: data.selectedId,
            });
            return data;
        }, { initialProps: { riskId: 10 } });
        await waitFor(() => expect(result.current.items.map(({ id }) => id)).toEqual([41]));
        act(() => result.current.setSelectedId(41));
        expect(result.current.selectedId).toBe(41);

        renders.length = 0;
        rerender({ riskId: 11 });
        expect(listForRisk).toHaveBeenLastCalledWith(11, { signal: expect.any(AbortSignal) as unknown });
        expect(renders.length).toBeGreaterThan(0);
        expect(renders).toEqual(renders.map(({ riskId }) => ({ riskId, itemIds: [], openId: null, selectedId: null })));
        expect(renders.every(({ riskId }) => riskId === 11)).toBe(true);
    });
});
