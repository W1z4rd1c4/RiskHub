import { afterAll, describe, expect, it, vi } from 'vitest';

import { KRIGaugeCard } from '@/components/kri/KRIGaugeCard';
import i18n from '@/i18n';
import { renderWithoutProviders, screen, userEvent, within } from '@test/render';

/**
 * #188: a linked KRI is a compact RelatedRecordSummary. The metric name is the
 * card's one action, the monitoring status keeps its KRI meaning, and an archived
 * KRI (Vendor → KRIs archived group) states a localized archived status instead
 * of losing it.
 */
const kri = {
    metric_name: 'Claims backlog',
    current_value: 12,
    lower_limit: 0,
    upper_limit: 20,
    unit: 'count',
    monitoring_status: 'breach',
} as const;

describe('KRIGaugeCard summary', () => {
    afterAll(async () => {
        await i18n.changeLanguage('en');
    });

    it('is one named action with the monitoring status as a badge', async () => {
        const user = userEvent.setup({ delay: null });
        const onClick = vi.fn();
        renderWithoutProviders(<KRIGaugeCard kri={kri} onClick={onClick} />);

        const article = screen.getByRole('article', { name: 'Claims backlog' });
        const action = within(article).getByRole('button', { name: 'Claims backlog' });
        expect(within(article).getByText('Breach')).toHaveAttribute('data-tone', 'danger');
        expect(within(article).queryByText('Archived')).not.toBeInTheDocument();
        await user.click(action);
        expect(onClick).toHaveBeenCalledOnce();
    });

    it.each([
        ['en', 'Archived'],
        ['cs', 'Archivované'],
    ])('states an archived KRI with the localized %s status and keeps the action', async (language, label) => {
        await i18n.changeLanguage(language);
        const onClick = vi.fn();
        renderWithoutProviders(<KRIGaugeCard kri={kri} archived titleAs="h4" onClick={onClick} />);

        const article = screen.getByRole('article', { name: 'Claims backlog' });
        expect(article).toHaveAttribute('data-archived', 'true');
        expect(within(article).getByText(label)).toHaveAttribute('data-tone', 'neutral');
        expect(within(article).getByRole('heading', { level: 4, name: 'Claims backlog' })).toBeInTheDocument();
        expect(within(article).getByRole('button', { name: 'Claims backlog' })).toBeEnabled();
    });
});
