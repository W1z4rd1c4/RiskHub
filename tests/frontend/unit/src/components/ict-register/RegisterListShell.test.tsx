import type { ComponentProps } from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import type { RegisterListWorkingSet } from '@/pages/shared/useRegisterUrlWorkingSet';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import { RegisterListShell } from '@/components/ict-register/RegisterListShell';

interface Row {
    id: number;
    name: string;
}

type View = 'all' | 'owner';

const rows: Row[] = [{ id: 1, name: 'Claims' }];

function workingSet(overrides: Partial<RegisterListWorkingSet<View>> = {}): RegisterListWorkingSet<View> {
    return {
        currentPage: 1, viewMode: 'all', sortField: null, sortDirection: null, selectedGroupValue: null,
        setCurrentPage: vi.fn(), updateViewMode: vi.fn(), updateSort: vi.fn(),
        selectGroup: vi.fn(), clearSelectedGroup: vi.fn(), ...overrides,
    };
}

function baseProps() {
    return {
        accessDeniedState: <div>Access denied</div>,
        allView: 'all' as const,
        canExport: true,
        columns: [{ key: 'name', label: 'Name', sortable: true }],
        createLabel: 'New',
        emptyMessage: 'No processes',
        exportLabel: 'Export',
        isAccessDenied: false,
        isError: false,
        isLoading: false,
        items: rows,
        itemsPerPage: 1,
        onRetry: vi.fn(),
        table: {
            keyExtractor: (row: Row) => row.id,
        },
        testIdPrefix: 'processes',
        title: 'Processes',
        subtitle: 'Register',
        toolbar: <div>Filters</div>,
        totalCount: 2,
        totalPages: 2,
        workingSet: workingSet(),
        views: [
            { value: 'all' as const, label: 'All' },
            { value: 'owner' as const, label: 'By owner' },
        ],
    };
}

function renderShell(overrides: Partial<ComponentProps<typeof RegisterListShell<Row, View>>> = {}) {
    const props = { ...baseProps(), ...overrides };
    return render(
        <MemoryRouter>
            <RegisterListShell<Row, View> {...props} />
        </MemoryRouter>,
    );
}

describe('RegisterListShell', () => {
    it('owns ordinary pressed view buttons, the sortable table seam, and pagination', () => {
        const onViewChange = vi.fn();
        const onSort = vi.fn();
        const onPageChange = vi.fn();
        renderShell({
            workingSet: workingSet({ setCurrentPage: onPageChange, updateViewMode: onViewChange, updateSort: onSort }),
        });

        expect(screen.getByRole('heading', { name: 'Processes' })).toBeInTheDocument();
        // #187: the view switch is the shared segmented control, a named aria-pressed group.
        const viewGroup = screen.getByRole('group', { name: 'Register view' });
        expect(within(viewGroup).getAllByRole('button').map((button) => button.textContent)).toEqual(['All', 'By owner']);
        expect(within(viewGroup).getByRole('button', { name: 'By owner' })).toHaveAttribute('aria-pressed', 'false');
        const all = screen.getByRole('button', { name: 'All' });
        expect(all).toHaveAttribute('aria-pressed', 'true');
        expect(all).not.toHaveAttribute('role', 'tab');
        fireEvent.click(screen.getByRole('button', { name: 'By owner' }));
        expect(onViewChange).toHaveBeenCalledWith('owner');

        fireEvent.click(screen.getByRole('button', { name: 'Name' }));
        expect(onSort).toHaveBeenCalledWith('name', 'asc');
        fireEvent.click(screen.getByRole('button', { name: 'Go to page 2' }));
        expect(onPageChange).toHaveBeenCalledWith(2);
        expect(screen.getByText('Claims')).toBeInTheDocument();
        expect(screen.getByText('Filters')).toBeInTheDocument();
    });

    it('owns the grouping drill-down configuration', () => {
        const onSelectGroup = vi.fn();
        renderShell({
            workingSet: workingSet({ viewMode: 'owner', selectGroup: onSelectGroup }),
            items: [],
            totalCount: 1,
            totalPages: 1,
            grouping: {
                groups: [{ value: 'owner:7', label: 'Alice', count: 1 }],
                selectedGroupLabel: null,
            },
        });

        fireEvent.click(screen.getByTestId('register-group-card'));
        expect(onSelectGroup).toHaveBeenCalledWith('owner:7', 'Alice');
    });

    it('renders domain group metadata without duplicating the group shell', () => {
        renderShell({
            workingSet: workingSet({ viewMode: 'owner' }),
            items: [],
            totalCount: 1,
            totalPages: 1,
            grouping: {
                groups: [{ value: 'owner:7', label: 'Alice', count: 1, meta: { role: 'Risk owner' } }],
                renderGroupBody: (group) => <span>{String(group.meta?.role)}</span>,
                selectedGroupLabel: null,
            },
        });

        expect(screen.getByText('Risk owner')).toBeInTheDocument();
    });

    it('shows the table loading contract while a selected group replaces prior summary groups', () => {
        const grouping = {
            groups: [{ value: 'owner:7', label: 'Alice', count: 1 }],
            selectedGroupLabel: null,
        };
        const { rerender } = renderShell({
            workingSet: workingSet({ viewMode: 'owner' }),
            items: [],
            totalCount: 1,
            totalPages: 1,
            grouping,
        });
        expect(screen.getByTestId('register-group-card')).toBeInTheDocument();

        rerender(
            <MemoryRouter>
                <RegisterListShell<Row, View>
                    {...baseProps()}
                    workingSet={workingSet({ viewMode: 'owner', selectedGroupValue: 'owner:7' })}
                    items={[]}
                    totalCount={1}
                    totalPages={1}
                    isLoading
                    grouping={{ ...grouping, selectedGroupLabel: 'Alice' }}
                />
            </MemoryRouter>,
        );

        expect(screen.getByTestId('sortable-table-skeleton')).toBeInTheDocument();
        expect(screen.queryByText('No processes')).not.toBeInTheDocument();
    });

    it('owns the export trigger and dialog lifecycle', () => {
        renderShell({
            exportDialog: ({ isOpen, onClose }) => isOpen ? (
                <div role="dialog" aria-label="Export processes">
                    <button type="button" onClick={onClose}>Close export</button>
                </div>
            ) : null,
        });

        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        fireEvent.click(screen.getByTestId('processes-export-button'));
        expect(screen.getByRole('dialog', { name: 'Export processes' })).toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: 'Close export' }));
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    it('uses the shared action loading contract without changing create or view behavior', () => {
        const onCreate = vi.fn();
        renderShell({
            canCreate: true,
            isExporting: true,
            onCreate,
            exportDialog: () => null,
        });

        const exportButton = screen.getByTestId('processes-export-button');
        expect(exportButton).toBeDisabled();
        expect(exportButton).toHaveAttribute('aria-busy', 'true');

        const createButton = screen.getByTestId('processes-create-button');
        expect(createButton).toHaveAttribute('type', 'button');
        fireEvent.click(createButton);
        expect(onCreate).toHaveBeenCalledOnce();

        expect(screen.getByTestId('processes-view-all')).toHaveAttribute('type', 'button');
    });

    it('owns loading, error/retry, empty, and access-denied rendering', () => {
        const onRetry = vi.fn();
        const { rerender } = renderShell({ items: [], isLoading: true, totalCount: 0, totalPages: 1, onRetry });
        expect(screen.getByTestId('sortable-table-skeleton')).toBeInTheDocument();

        rerender(
            <MemoryRouter>
                <RegisterListShell<Row, View>
                    {...baseProps()}
                    items={[]}
                    totalCount={0}
                    totalPages={1}
                    isError
                    errorMessage="Load failed"
                    onRetry={onRetry}
                />
            </MemoryRouter>,
        );
        expect(screen.getByText('Load failed')).toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
        expect(onRetry).toHaveBeenCalledOnce();

        rerender(
            <MemoryRouter>
                <RegisterListShell<Row, View>
                    {...baseProps()}
                    items={[]}
                    totalCount={0}
                    totalPages={1}
                />
            </MemoryRouter>,
        );
        expect(screen.getByText('No processes')).toBeInTheDocument();

        rerender(
            <MemoryRouter>
                <RegisterListShell<Row, View> {...baseProps()} isAccessDenied />
            </MemoryRouter>,
        );
        expect(screen.getByText('Access denied')).toBeInTheDocument();
        expect(screen.queryByTestId('processes-register-shell')).not.toBeInTheDocument();
        // D7: the denied register still has its one page h1.
        expect(screen.getByTestId('processes-register-access-denied')).toBeInTheDocument();
        expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
        expect(screen.getByRole('heading', { level: 1, name: 'Processes' })).toBeInTheDocument();
        expect(screen.queryByText('Filters')).not.toBeInTheDocument();
    });

    it('keeps last-good rows visible behind the shared retry banner', () => {
        renderShell({ isError: true, errorMessage: 'Refresh failed' });

        expect(screen.getByText('Claims')).toBeInTheDocument();
        expect(screen.getByRole('alert')).toHaveTextContent('Refresh failed');
    });

    it('keeps last-good group cards visible behind one shared retry banner', () => {
        const onRetry = vi.fn();
        renderShell({
            workingSet: workingSet({ viewMode: 'owner' }),
            items: [],
            isError: true,
            errorMessage: 'Grouped refresh failed',
            onRetry,
            grouping: {
                groups: [{ value: 'owner:7', label: 'Alice', count: 1 }],
                selectedGroupLabel: null,
            },
        });

        expect(screen.getByTestId('register-group-card')).toHaveTextContent('Alice');
        expect(screen.getAllByRole('alert')).toHaveLength(1);
        expect(screen.getByRole('alert')).toHaveTextContent('Grouped refresh failed');
        fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
        expect(onRetry).toHaveBeenCalledOnce();
    });

    it('keeps last-good selected-group rows visible behind one shared retry banner', () => {
        renderShell({
            workingSet: workingSet({ viewMode: 'owner', selectedGroupValue: 'owner:7' }),
            isError: true,
            errorMessage: 'Selected group refresh failed',
            grouping: {
                groups: [{ value: 'owner:7', label: 'Alice', count: 1 }],
                selectedGroupLabel: 'Alice',
            },
        });

        expect(screen.getByText('Claims')).toBeInTheDocument();
        expect(screen.getAllByRole('alert')).toHaveLength(1);
        expect(screen.getByRole('alert')).toHaveTextContent('Selected group refresh failed');
    });

    it('distinguishes an initial grouped failure from a successful empty result', () => {
        const grouping = {
            groups: [],
            selectedGroupLabel: null,
        };
        const { rerender } = renderShell({
            workingSet: workingSet({ viewMode: 'owner' }),
            items: [],
            totalCount: 0,
            totalPages: 1,
            isError: true,
            errorMessage: 'Initial grouped load failed',
            grouping,
        });

        expect(screen.getByRole('alert')).toHaveTextContent('Initial grouped load failed');
        expect(screen.queryByText('No processes')).not.toBeInTheDocument();
        expect(screen.queryByTestId('register-group-card')).not.toBeInTheDocument();

        rerender(
            <MemoryRouter>
                <RegisterListShell<Row, View>
                    {...baseProps()}
                    workingSet={workingSet({ viewMode: 'owner' })}
                    items={[]}
                    totalCount={0}
                    totalPages={1}
                    grouping={grouping}
                />
            </MemoryRouter>,
        );

        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
        expect(screen.getByText('No processes')).toBeInTheDocument();
    });
});
