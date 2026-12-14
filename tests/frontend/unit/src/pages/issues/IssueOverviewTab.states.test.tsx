import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it } from 'vitest';

import i18n from '@/i18n';
import { IssueOverviewTab } from '@/pages/issues/issue-detail/IssueOverviewTab';
import type { Issue } from '@/types/issue';
import { renderWithoutProviders, screen, within } from '@test/render';

const t = ((key: string, options?: Record<string, unknown>) =>
    i18n.t(key, { ns: 'issues', defaultValue: key, ...(options ?? {}) })) as never;

const issue = {
    id: 7,
    title: 'Backlog',
    source_type: 'manual',
    source_display: 'Manual',
    owner_user_name: 'Ava',
    department_name: 'Claims',
    opened_at: '2026-09-30T10:00:00Z',
    due_at: null,
    created_by_name: 'Ava',
    links: [],
    exceptions: [],
} as unknown as Issue;

function renderOverview() {
    renderWithoutProviders(
        <MemoryRouter>
            <IssueOverviewTab issue={issue} sourceLabel={(value) => value} t={t} />
        </MemoryRouter>,
    );
}

/** The block under a sub-section heading (the heading's parent wraps the heading and its content). */
function subsection(name: string): HTMLElement {
    return screen.getByRole('heading', { name }).parentElement as HTMLElement;
}

afterEach(async () => {
    await i18n.changeLanguage('en');
});

describe('IssueOverviewTab genuine-empty sub-sections (#191)', () => {
    it('renders no linked entities and no exceptions as shared EmptyStates under their own headings', () => {
        renderOverview();

        const links = within(subsection('Linked Entities')).getByTestId('issue-links-empty');
        expect(links).toHaveTextContent('No linked entities.');
        expect(links).toHaveAttribute('data-kind', 'no-data');

        const exceptions = within(subsection('Exceptions')).getByTestId('issue-exceptions-empty');
        expect(exceptions).toHaveTextContent('No exceptions recorded.');
        expect(exceptions).toHaveAttribute('data-kind', 'no-data');
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    it('does not mount the static empty blocks as live regions: nothing is announced on load (C2-g5)', () => {
        renderOverview();
        expect(screen.queryAllByRole('status')).toEqual([]);
        expect(document.querySelectorAll('[aria-live], [role="status"], [role="alert"]')).toHaveLength(0);
    });

    it('localizes the empty copy for Czech', async () => {
        await i18n.changeLanguage('cs');
        renderOverview();
        expect([screen.getByTestId('issue-links-empty'), screen.getByTestId('issue-exceptions-empty')].map((node) => node.textContent)).toEqual([
            i18n.t('detail.messages.no_linked_entities', { ns: 'issues' }),
            i18n.t('detail.messages.no_exceptions', { ns: 'issues' }),
        ]);
        expect(i18n.t('detail.messages.no_exceptions', { ns: 'issues' })).not.toBe('No exceptions recorded.');
    });
});
