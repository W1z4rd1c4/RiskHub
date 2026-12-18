import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { ControlFormOwnershipStep } from '@/components/control-form/ControlFormOwnershipStep';
import type { UserLookupItem } from '@/services/lookupApi';
import type { Control } from '@/types/control';
import { renderWithoutProviders, screen, userEvent, within } from '@test/render';

/**
 * #187: the owner role filter is the shared segmented control (a named group of
 * `aria-pressed` options). Choosing a role keeps the existing owner behaviour:
 * a role with exactly one user selects that user; any other role clears the
 * owner and department; "All" only clears the filter.
 */

const LABELS: Record<string, string> = {
    'risks:form.owner_search.role_filter': 'Filter owners by role',
    'common:labels.all': 'All',
    'common:roles.risk_manager': 'Risk manager',
    'common:roles.employee': 'Employee',
};
const t = (key: string) => LABELS[key] ?? key;

const USERS = [
    { id: 1, name: 'Rita Manager', email: 'rita@example.com', role_name: 'risk_manager', department_id: 3 },
    { id: 2, name: 'Eva Employee', email: 'eva@example.com', role_name: 'employee', department_id: 3 },
    { id: 3, name: 'Ed Employee', email: 'ed@example.com', role_name: 'employee', department_id: 3 },
] as UserLookupItem[];

function Harness({ handleInputChange }: { handleInputChange: (field: keyof Control, value: unknown) => void }) {
    const [roleFilter, setRoleFilter] = useState('');
    return (
        <ControlFormOwnershipStep
            t={t}
            isLoadingLookups={false}
            formData={{ department_id: 3 }}
            departments={[{ id: 3, name: 'Operations', code: 'OPS' }]}
            users={USERS}
            filteredUsers={USERS}
            uniqueRoles={['risk_manager', 'employee']}
            roleFilter={roleFilter}
            ownerSearch=""
            setRoleFilter={setRoleFilter}
            setOwnerSearch={vi.fn()}
            handleInputChange={handleInputChange}
        />
    );
}

describe('ControlFormOwnershipStep role filter', () => {
    it('is a named segmented group that keeps the one-match / many-match owner behaviour', async () => {
        const user = userEvent.setup({ delay: null });
        const handleInputChange = vi.fn<(field: keyof Control, value: unknown) => void>();
        renderWithoutProviders(<Harness handleInputChange={handleInputChange} />);

        const group = screen.getByRole('group', { name: 'Filter owners by role' });
        const options = within(group).getAllByRole('button');
        expect(options.map((option) => option.textContent)).toEqual(['All', 'Risk manager', 'Employee']);
        expect(options.map((option) => option.getAttribute('aria-pressed'))).toEqual(['true', 'false', 'false']);

        await user.click(within(group).getByRole('button', { name: 'Risk manager' }));
        expect(within(group).getByRole('button', { name: 'Risk manager' })).toHaveAttribute('aria-pressed', 'true');
        expect(handleInputChange.mock.calls).toEqual([['control_owner_id', 1]]);

        handleInputChange.mockClear();
        await user.click(within(group).getByRole('button', { name: 'Employee' }));
        expect(handleInputChange.mock.calls).toEqual([['control_owner_id', undefined], ['department_id', undefined]]);

        handleInputChange.mockClear();
        await user.click(within(group).getByRole('button', { name: 'All' }));
        expect(within(group).getByRole('button', { name: 'All' })).toHaveAttribute('aria-pressed', 'true');
        expect(handleInputChange).not.toHaveBeenCalled();
    });
});
