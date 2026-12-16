import { issueFixture, kriFixture } from './__tests__/pageFixtures';
import { describe, expect, it, vi } from 'vitest';

import i18n from '@/i18n';
import type { SafeTFunction } from '@/i18n/hooks';
import { buildIssueColumns } from '@/pages/issues/issueColumns';
import { buildKriColumns } from '@/pages/kris/kriColumns';
import { renderWithoutProviders, screen } from '@test/render';

const t = ((key: string, options?: Record<string, unknown>) => i18n.t(key, { defaultValue: key, ...options })) as SafeTFunction;

/** Audit §4.9 / PG-29: the pending-approval badge on the KRI and Issue registers too. */
describe('pending-approval register badges', () => {
    it('matches the server deadline rule and distinguishes an active exception from a closed issue', () => {
        const dateTime = () => '10 Mar 2026';
        const relative = () => 'yesterday';
        const columns = buildIssueColumns({ format: { dateTime, relative }, now: Date.parse('2026-03-11T00:00:00Z'), t });
        const due = columns.find((column) => column.key === 'due_at');
        const issue = issueFixture({
            status: 'in_progress',
            due_at: '2026-03-10T00:00:00Z',
            capabilities: { has_active_exception: true },
        });
        const { rerender } = renderWithoutProviders(<>{due?.render?.(issue, 0)}</>);
        expect(screen.getByText('Overdue')).toBeInTheDocument();
        expect(screen.getByText('Active exception')).toBeInTheDocument();
        expect(screen.getByText('yesterday')).toBeInTheDocument();
        expect(screen.getByText('10 Mar 2026')).toHaveAttribute('datetime', issue.due_at);
        rerender(<>{due?.render?.({ ...issue, status: 'closed' }, 0)}</>);
        expect(screen.queryByText('Overdue')).not.toBeInTheDocument();
        expect(screen.queryByText('yesterday')).not.toBeInTheDocument();
        rerender(<>{due?.render?.({ ...issue, due_at: '2026-03-11T01:00:00+01:00' }, 0)}</>);
        expect(screen.queryByText('Overdue')).not.toBeInTheDocument();
        rerender(<>{due?.render?.({ ...issue, due_at: null }, 0)}</>);
        expect(screen.getByText(i18n.t('common:fallbacks.not_set'))).toBeInTheDocument();
    });

    it('marks a KRI with any pending approval', () => {
        const columns = buildKriColumns({ language: 'en', onRestore: vi.fn(), t });
        const name = columns.find((column) => column.key === 'metric_name');
        const kri = kriFixture({
            id: 4,
            metric_name: 'Loss ratio',
            capabilities: { has_pending_value_submission_approval: true },
        });
        renderWithoutProviders(<>{name?.render?.(kri, 0)}</>);
        expect(screen.getByTestId('kri-pending-4')).toHaveTextContent('Pending approval');
    });

    it('marks an issue with a pending exception request and translates its badges', () => {
        const columns = buildIssueColumns({ format: { dateTime: () => '', relative: () => '' }, t });
        const title = columns.find((column) => column.key === 'title');
        const issue = issueFixture({
            id: 9,
            title: 'Backup gap',
            status: 'in_progress',
            severity: 'high',
            capabilities: { has_pending_exception_request: true },
        });
        renderWithoutProviders(<>{title?.render?.(issue, 0)}</>);
        expect(screen.getByTestId('issue-pending-9')).toBeInTheDocument();
        expect(screen.getByText('In progress')).toBeInTheDocument();
        expect(screen.queryByText('in_progress')).not.toBeInTheDocument();
    });
});
