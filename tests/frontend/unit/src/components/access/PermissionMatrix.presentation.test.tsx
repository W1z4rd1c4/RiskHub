import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import * as axe from 'axe-core';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { PermissionChips, PermissionMatrix } from '@/components/access/PermissionMatrix';
import i18n from '@/i18n';

const AXE_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];

afterEach(async () => {
    await i18n.changeLanguage('en');
});

describe('permission access presentation', () => {
    it('uses English task labels and discloses raw tokens only on request', async () => {
        await i18n.changeLanguage('en');
        const user = userEvent.setup({ delay: null });

        render(<PermissionMatrix permissions={['risks:write', 'activity_log:read', 'legacy_permission']} />);

        expect(screen.getByText('Can manage risks')).toBeVisible();
        expect(screen.getByText('Can view activity log')).toBeVisible();
        expect(screen.getByText('Restricted permission')).toBeVisible();
        expect(screen.getByText('Additional access')).toBeVisible();

        for (const token of ['risks:write', 'activity_log:read', 'legacy_permission']) {
            expect(screen.getByText(token)).not.toBeVisible();
            expect(screen.queryByTitle(token)).not.toBeInTheDocument();
        }

        await user.click(screen.getByText('Technical details'));
        for (const token of ['risks:write', 'activity_log:read', 'legacy_permission']) {
            expect(screen.getByText(token)).toBeVisible();
        }
    });

    it('renders read-only permissions as a list with a text state, not disabled buttons (GAP-D-16)', async () => {
        await i18n.changeLanguage('en');

        render(<PermissionMatrix permissions={['risks:write', 'legacy_permission']} />);

        const chips = screen.getAllByTestId('permission-matrix-action');
        expect(chips).toHaveLength(2);
        for (const chip of chips) {
            expect(chip.closest('button')).toBeNull();
            expect(chip.closest('li')).not.toBeNull();
            // The granted state is text for assistive technology, not only a glyph or colour.
            expect(within(chip).getByText('Granted')).toBeInTheDocument();
        }
        expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    });

    it('uses Czech task labels and a localized restricted fallback', async () => {
        await i18n.changeLanguage('cs');

        render(<PermissionChips permissions={['approvals:write', 'legacy_permission']} />);

        expect(screen.getByText('Může vyřešit schválení')).toBeVisible();
        expect(screen.getByText('Omezené oprávnění')).toBeVisible();
        expect(screen.queryByText('approvals:write')).not.toBeInTheDocument();
        expect(screen.queryByText('legacy_permission')).not.toBeInTheDocument();
    });

    it('preserves editable permission changes while presenting task labels', async () => {
        await i18n.changeLanguage('en');
        const user = userEvent.setup({ delay: null });
        const onPermissionsChange = vi.fn();

        render(
            <PermissionMatrix
                permissions={[]}
                editable
                onPermissionsChange={onPermissionsChange}
            />,
        );

        const toggle = screen.getByRole('checkbox', { name: 'Can manage risks' });
        expect(toggle).not.toBeChecked();
        await user.click(toggle);
        expect(toggle).toBeChecked();
        expect(onPermissionsChange).toHaveBeenLastCalledWith(['risks:write']);
    });

    it('has no structural accessibility violations in the disclosure state', async () => {
        await i18n.changeLanguage('en');
        const user = userEvent.setup({ delay: null });
        const { container } = render(
            <PermissionMatrix permissions={['risks:write', 'legacy_permission']} />,
        );

        await user.click(screen.getByText('Technical details'));
        const results = await axe.run(container, {
            runOnly: { type: 'tag', values: AXE_TAGS },
            rules: { 'color-contrast': { enabled: false } },
        });
        const summary = results.violations
            .map((violation) => `${violation.id} (${violation.nodes.length}): ${violation.help}`)
            .join('\n');
        expect(summary, summary).toBe('');
    });
});
