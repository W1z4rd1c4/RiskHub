import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import { userEvent } from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import type { HTMLAttributes, ReactNode } from 'react';

import i18n from '@/i18n';

import { AccessEditModal } from '@/components/access/AccessEditModal';
import { ApiClientError } from '@/services/apiClient';
import type { AccessUserRead, RoleWithPermissions } from '@/types/access';
import { applyAuthenticatedSession } from '@/services/session';
import { __resetSessionStoreForTests } from '@/services/session/store';
import { server } from '@test/mocks/server';
import { mockAuthUser } from '@test/mocks/handlers';

vi.mock('framer-motion', () => ({
    AnimatePresence: ({ children }: { children: ReactNode }) => <>{children}</>,
    motion: {
        div: ({ children, ...props }: HTMLAttributes<HTMLDivElement>) => <div {...props}>{children}</div>,
    },
}));

vi.mock('@/components/ui/ThemedSelect', () => ({
    ThemedSelect: ({
        value,
        onValueChange,
        options,
        placeholder,
        allowEmpty,
        emptyLabel,
        className,
    }: {
        value: string;
        onValueChange: (value: string) => void;
        options: Array<{ value: string; label: string }>;
        placeholder?: string;
        allowEmpty?: boolean;
        emptyLabel?: string;
        className?: string;
    }) => (
        <select
            aria-label={placeholder ?? 'select'}
            className={className}
            value={value}
            onChange={(event) => onValueChange(event.target.value)}
        >
            {allowEmpty && <option value="">{emptyLabel ?? placeholder ?? 'None'}</option>}
            {options.map((option) => (
                <option key={option.value} value={option.value}>
                    {option.label}
                </option>
            ))}
        </select>
    ),
}));

const accessApiMocks = vi.hoisted(() => ({
    listAccessRoles: vi.fn(),
    listAccessUsers: vi.fn(),
    updateAccessUser: vi.fn(),
}));

const departmentApiMocks = vi.hoisted(() => ({
    getDepartments: vi.fn(),
}));

vi.mock('@/services/accessApi', () => ({
    accessApi: accessApiMocks,
}));

vi.mock('@/services/departmentApi', () => ({
    departmentApi: departmentApiMocks,
}));

function makeRole(id: number, name: string, displayName: string): RoleWithPermissions {
    return {
        id,
        name,
        display_name: displayName,
        description: `${displayName} role`,
        permissions: [],
    };
}

function makeAccessUser(overrides: Partial<AccessUserRead> = {}): AccessUserRead {
    return {
        id: 42,
        email: 'user@riskhub.test',
        name: 'Original User',
        is_active: true,
        role_id: 2,
        role: {
            id: 2,
            name: 'employee',
            display_name: 'Employee',
            description: 'Standard employee',
        },
        department_id: 10,
        department_name: 'Operations',
        manager_id: null,
        manager_name: null,
        access_scope: 'department',
        scope_label: 'Department',
        effective_permissions: ['risks:read'],
        capabilities: {
            can_edit_identity: true,
            can_edit_business_access: true,
            can_edit_role: true,
            can_deactivate: true,
            can_revoke_sessions: true,
            can_change_active_status: true,
            can_break_glass_enable: false,
        },
        ...overrides,
    };
}

describe('AccessEditModal', () => {
    afterEach(() => __resetSessionStoreForTests());
    beforeEach(() => {
        accessApiMocks.listAccessRoles.mockReset();
        accessApiMocks.listAccessUsers.mockReset();
        accessApiMocks.updateAccessUser.mockReset();
        departmentApiMocks.getDepartments.mockReset();
        accessApiMocks.listAccessRoles.mockResolvedValue([
            makeRole(1, 'admin', 'Administrator'),
            makeRole(2, 'employee', 'Employee'),
            makeRole(3, 'department_head', 'Department Head'),
        ]);
        accessApiMocks.listAccessUsers.mockResolvedValue([]);
        accessApiMocks.updateAccessUser.mockResolvedValue(makeAccessUser());
        departmentApiMocks.getDepartments.mockResolvedValue([]);
    });

    it('blocks lifecycle actions during an access write and after its outcome becomes unknown', async () => {
        applyAuthenticatedSession({ access_token: 'admin-test-token', token_type: 'bearer', user: { ...mockAuthUser, access_scope: 'global' } });
        server.use(
            http.get('*/api/v1/users/42/local-auth/status', () => HttpResponse.json({ user_id: 42, authority_version: 7,
                enrollment_state: 'enrolled', local_suspended: false, recovery_pending: false, is_active: true, delivery_status: 'sent' })),
            http.get('*/api/v1/auth/local/account', () => HttpResponse.json({ mfa_enabled: false, factor_required: false, mfa_policy: 'optional' })),
        );
        let rejectUpdate!: (error: Error) => void;
        accessApiMocks.updateAccessUser.mockReturnValue(new Promise((_resolve, reject) => { rejectUpdate = reject; }));
        const onSaved = vi.fn();
        const onClose = vi.fn();
        render(<AccessEditModal isOpen nativeLifecycle user={makeAccessUser({ capabilities: {
            ...makeAccessUser().capabilities, can_request_password_reset: true,
        } })} onSaved={onSaved} onClose={onClose} />);
        const user = userEvent.setup();
        const reset = await screen.findByRole('button', { name: /send password reset link/i });
        await waitFor(() => expect(reset).toBeEnabled());
        await user.click(reset);
        await user.type(screen.getByLabelText(/^reason/i), 'Requested reset');
        const name = await screen.findByDisplayValue('Original User');
        await user.clear(name);
        await user.type(name, 'Updated User');
        await user.click(screen.getByRole('button', { name: /^save/i }));
        expect(screen.getByRole('button', { name: /confirm account action/i })).toBeDisabled();
        expect(screen.getByRole('button', { name: /refresh account status/i })).toBeDisabled();
        await act(() => { rejectUpdate(new Error('Connection lost after sending request'));     return Promise.resolve();
        });
        await screen.findByText(/outcome is unknown/i);
        expect(screen.getByRole('button', { name: /confirm account action/i })).toBeDisabled();
        expect(screen.getByRole('button', { name: /^save/i })).toBeDisabled();
        expect(onSaved).not.toHaveBeenCalled();
        expect(onClose).not.toHaveBeenCalled();
    });

    it('submits platform fields and admin role assignment for Admin', async () => {
        const onClose = vi.fn();
        const onSaved = vi.fn();

        render(
            <AccessEditModal
                isOpen
                onClose={onClose}
                user={makeAccessUser({
                    capabilities: {
                        can_edit_identity: true,
                        can_edit_business_access: false,
                        can_edit_role: true,
                        can_deactivate: true,
                        can_revoke_sessions: true,
                        can_change_active_status: true,
                        can_break_glass_enable: false,
                    },
                })}
                onSaved={onSaved}
            />
        );

        const user = userEvent.setup();
        const [nameInput, emailInput] = await screen.findAllByRole('textbox');

        expect(accessApiMocks.listAccessRoles).toHaveBeenCalledTimes(1);
        expect(departmentApiMocks.getDepartments).not.toHaveBeenCalled();
        expect(accessApiMocks.listAccessUsers).not.toHaveBeenCalled();
        expect(screen.queryByRole('radio', { name: /employee/i })).not.toBeInTheDocument();
        expect(screen.queryByRole('radio', { name: /department head/i })).not.toBeInTheDocument();
        expect(screen.queryByLabelText(/department/i)).not.toBeInTheDocument();
        expect(screen.queryByLabelText(/reports to/i)).not.toBeInTheDocument();
        expect(screen.queryByText(/global/i)).not.toBeInTheDocument();

        await user.clear(nameInput);
        await user.type(nameInput, 'Updated User');
        await user.clear(emailInput);
        await user.type(emailInput, 'updated.user@riskhub.test');
        await user.click(screen.getByRole('radio', { name: /administrator/i }));
        await user.click(screen.getByRole('button', { name: /save/i }));

        await waitFor(() => {
            expect(accessApiMocks.updateAccessUser).toHaveBeenCalledWith(42, {
                name: 'Updated User',
                email: 'updated.user@riskhub.test',
                role_id: 1,
            });
        });
        expect(accessApiMocks.updateAccessUser).toHaveBeenCalledTimes(1);
        expect(onSaved).toHaveBeenCalledTimes(1);
        expect(onClose).toHaveBeenCalledTimes(1);
    });

    it('keeps the modal open after a duplicate-email failure without partial success callbacks', async () => {
        accessApiMocks.updateAccessUser.mockRejectedValue(
            new ApiClientError({
                status: 400,
                code: 'REQUEST_FAILED',
                messageKey: 'errorKeys.request_failed',
                rawMessage: 'Email already registered',
            })
        );

        const onClose = vi.fn();
        const onSaved = vi.fn();

        render(
            <AccessEditModal
                isOpen
                onClose={onClose}
                user={makeAccessUser()}
                onSaved={onSaved}
            />
        );

        const user = userEvent.setup();
        const [nameInput, emailInput] = await screen.findAllByRole('textbox');

        await user.clear(nameInput);
        await user.type(nameInput, 'Pending User');
        await user.clear(emailInput);
        await user.type(emailInput, 'duplicate@riskhub.test');
        await user.click(screen.getByRole('radio', { name: /administrator/i }));
        await user.click(screen.getByRole('button', { name: /save/i }));

        await waitFor(() => {
            expect(accessApiMocks.updateAccessUser).toHaveBeenCalledTimes(1);
        });
        expect(onSaved).not.toHaveBeenCalled();
        expect(onClose).not.toHaveBeenCalled();
        expect(screen.getByText('Request failed. Please try again.')).toBeInTheDocument();
        expect(screen.queryByText('Email already registered')).not.toBeInTheDocument();
        expect(screen.getByDisplayValue('Pending User')).toBeInTheDocument();
        expect(screen.getByDisplayValue('duplicate@riskhub.test')).toBeInTheDocument();
    });

    it('clears stale submit errors when reopened for a new edit session', async () => {
        accessApiMocks.updateAccessUser.mockRejectedValueOnce(
            new ApiClientError({
                status: 400,
                code: 'REQUEST_FAILED',
                messageKey: 'errorKeys.request_failed',
                rawMessage: 'Email already registered',
            })
        );

        const onClose = vi.fn();
        const onSaved = vi.fn();
        const modalUser = makeAccessUser();

        const { rerender } = render(
            <AccessEditModal
                isOpen
                onClose={onClose}
                user={modalUser}
                onSaved={onSaved}
            />
        );

        const user = userEvent.setup();
        const [, emailInput] = await screen.findAllByRole('textbox');
        await user.clear(emailInput);
        await user.type(emailInput, 'duplicate@riskhub.test');
        await user.click(screen.getByRole('radio', { name: /administrator/i }));
        await user.click(screen.getByRole('button', { name: /save/i }));

        expect(await screen.findByText('Request failed. Please try again.')).toBeInTheDocument();
        expect(screen.queryByText('Email already registered')).not.toBeInTheDocument();

        rerender(
            <AccessEditModal
                isOpen={false}
                onClose={onClose}
                user={modalUser}
                onSaved={onSaved}
            />
        );
        rerender(
            <AccessEditModal
                isOpen
                onClose={onClose}
                user={modalUser}
                onSaved={onSaved}
            />
        );

        await screen.findByDisplayValue('user@riskhub.test');
        expect(screen.queryByText('Request failed. Please try again.')).not.toBeInTheDocument();
    });

    it('submits business access edits for CRO without platform fields or Admin role', async () => {
        departmentApiMocks.getDepartments.mockResolvedValue([
            { id: 20, name: 'Finance' },
        ]);
        accessApiMocks.listAccessUsers.mockResolvedValue([
            makeAccessUser({ id: 77, name: 'Manager User', email: 'manager@riskhub.test' }),
        ]);

        const onClose = vi.fn();
        const onSaved = vi.fn();

        render(
            <AccessEditModal
                isOpen
                onClose={onClose}
                user={makeAccessUser({
                    capabilities: {
                        can_edit_identity: false,
                        can_edit_business_access: true,
                        can_edit_role: true,
                        can_deactivate: false,
                        can_revoke_sessions: false,
                        can_change_active_status: false,
                        can_break_glass_enable: false,
                    },
                })}
                onSaved={onSaved}
            />
        );

        const user = userEvent.setup();
        await screen.findByText('Employee');
        expect(screen.queryByDisplayValue('Original User')).not.toBeInTheDocument();
        expect(screen.queryByDisplayValue('user@riskhub.test')).not.toBeInTheDocument();
        expect(screen.queryByRole('radio', { name: /administrator/i })).not.toBeInTheDocument();
        expect(accessApiMocks.listAccessRoles).toHaveBeenCalledTimes(1);
        expect(departmentApiMocks.getDepartments).toHaveBeenCalledTimes(1);
        expect(accessApiMocks.listAccessUsers).toHaveBeenCalledTimes(1);

        await user.click(screen.getByRole('radio', { name: /department head/i }));
        await user.selectOptions(screen.getByLabelText(/no department/i), '20');
        await user.selectOptions(screen.getByLabelText(/no manager/i), '77');
        await user.click(screen.getByText(/global/i));
        await user.click(screen.getByRole('button', { name: /save/i }));

        await waitFor(() => {
            expect(accessApiMocks.updateAccessUser).toHaveBeenCalledWith(42, {
                role_id: 3,
                department_id: 20,
                manager_id: 77,
                access_scope: 'global',
            });
        });
        expect(onSaved).toHaveBeenCalledTimes(1);
        expect(onClose).toHaveBeenCalledTimes(1);
    });

    it('exposes the role and access-scope choices as named radio groups with the current selection (AX-04, GAP-D-16)', async () => {
        departmentApiMocks.getDepartments.mockResolvedValue([{ id: 10, name: 'Operations' }]);
        render(
            <AccessEditModal
                isOpen
                onClose={vi.fn()}
                user={makeAccessUser({
                    capabilities: {
                        can_edit_identity: false,
                        can_edit_business_access: true,
                        can_edit_role: true,
                        can_deactivate: false,
                        can_revoke_sessions: false,
                        can_change_active_status: false,
                        can_break_glass_enable: false,
                    },
                })}
                onSaved={vi.fn()}
            />
        );

        const user = userEvent.setup();
        const roleGroup = await screen.findByRole('radiogroup', { name: /role/i });
        const employee = within(roleGroup).getByRole('radio', { name: 'Employee' });
        const head = within(roleGroup).getByRole('radio', { name: 'Department Head' });
        expect(employee).toBeChecked();
        expect(head).not.toBeChecked();

        await user.click(head);
        expect(head).toBeChecked();
        expect(employee).not.toBeChecked();

        const scopeGroup = screen.getByRole('radiogroup', { name: /access scope/i });
        expect(within(scopeGroup).getByRole('radio', { name: /department/i })).toBeChecked();
    });

    it('uses backend capabilities to hide locally allowed access actions', async () => {
        const onClose = vi.fn();
        const onSaved = vi.fn();

        render(
            <AccessEditModal
                isOpen
                onClose={onClose}
                user={makeAccessUser({
                    capabilities: {
                        can_edit_identity: false,
                        can_edit_business_access: false,
                        can_edit_role: false,
                        can_deactivate: false,
                        can_revoke_sessions: false,
                        can_change_active_status: false,
                        can_break_glass_enable: false,
                    },
                })}
                onSaved={onSaved}
            />
        );

        await screen.findByText('Original User');

        expect(screen.queryByDisplayValue('Original User')).not.toBeInTheDocument();
        expect(screen.queryByRole('radio', { name: /administrator/i })).not.toBeInTheDocument();
        expect(screen.queryByLabelText(/department/i)).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: /save/i })).toBeDisabled();
    });

    it.each([null, undefined])('hides editable fields and prevents payload fields when capabilities are %s', async (capabilities) => {
        const onClose = vi.fn();
        const onSaved = vi.fn();
        const user = makeAccessUser();
        // Exercise malformed server metadata without weakening the valid fixture contract.
        Reflect.set(user, 'capabilities', capabilities);

        render(
            <AccessEditModal
                isOpen
                onClose={onClose}
                user={user}
                onSaved={onSaved}
            />
        );

        await screen.findByText('Original User');

        expect(screen.queryByDisplayValue('Original User')).not.toBeInTheDocument();
        expect(screen.queryByRole('radio', { name: /administrator/i })).not.toBeInTheDocument();
        expect(screen.queryByLabelText(/department/i)).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: /save/i })).toBeDisabled();
        expect(accessApiMocks.updateAccessUser).not.toHaveBeenCalled();
    });
    it('keeps verified native email out of the transaction while allowing an authorized name edit', async () => {
        const target = makeAccessUser();
        target.capabilities.verified_identity_fields = ['email'];
        render(<AccessEditModal isOpen user={target} onClose={vi.fn()} onSaved={vi.fn()} />);
        const name = await screen.findByLabelText(/full name/i);
        expect(screen.getByLabelText(/email address/i)).toBeDisabled();
        expect(screen.getByText(/Users change their recovery email in Account security/)).toBeInTheDocument();
        const user = userEvent.setup();
        await user.clear(name);
        await user.type(name, 'Verified native user');
        await user.click(screen.getByRole('button', { name: /save/i }));
        expect(accessApiMocks.updateAccessUser).toHaveBeenCalledWith(target.id, { name: 'Verified native user' });
    });

    it('shows Entra-owned name and email as read-only', async () => {
        const target = makeAccessUser();
        target.capabilities.directory_owned_fields = ['name', 'email'];
        target.capabilities.can_edit_identity = false;
        render(<AccessEditModal isOpen user={target} onClose={vi.fn()} onSaved={vi.fn()} />);
        expect(await screen.findByLabelText(/full name/i)).toBeDisabled();
        expect(screen.getByLabelText(/email address/i)).toBeDisabled();
        expect(screen.getByText(/These identity fields are managed in Microsoft Entra/)).toBeInTheDocument();
    });

    it.each(['native', 'directory'])('shows Czech ownership reason for %s fields', async (mode) => {
        await act(async () => { await i18n.changeLanguage('cs'); });
        try {
            const target = makeAccessUser();
            if (mode === 'native') target.capabilities.verified_identity_fields = ['email'];
            else {
                target.capabilities.directory_owned_fields = ['name', 'email'];
                target.capabilities.can_edit_identity = false;
            }
            render(<AccessEditModal isOpen user={target} onClose={vi.fn()} onSaved={vi.fn()} />);
            expect(await screen.findByDisplayValue(target.email)).toBeDisabled();
            if (mode === 'directory') expect(screen.getByDisplayValue(target.name)).toBeDisabled();
            expect(screen.getByText(mode === 'native'
                ? 'Uživatelé mění e-mail pro obnovení po ověření v Zabezpečení účtu. Nedostupnou adresu řešte řízeným obnovením.'
                : 'Tyto údaje spravuje Microsoft Entra. Změňte je v adresáři.')).toBeInTheDocument();
            expect(accessApiMocks.updateAccessUser).not.toHaveBeenCalled();
        } finally {
            await act(async () => { await i18n.changeLanguage('en'); });
        }
    });

});
