import { render, screen, within } from '@testing-library/react';
import type { HTMLAttributes, ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import { ConfirmDialog } from '@/components/ConfirmDialog';
import { SortableTable, type Column } from '@/components/tables/SortableTable';
import { StepIndicator } from '@/components/ui/StepIndicator';
import { ReadAccessDeniedState } from '@/pages/shared/ReadAccessDeniedState';

vi.mock('framer-motion', () => ({
    AnimatePresence: ({ children }: { children: ReactNode }) => <>{children}</>,
    motion: {
        div: ({ children, ...props }: HTMLAttributes<HTMLDivElement>) => <div {...props}>{children}</div>,
    },
}));

// DS-01 / DS-03 (Phase 0.11): shared shells render text through theme tokens so it
// stays readable in the light, dark and riskhub themes. Raw `text-white` and
// `text-slate-*` shades are only legitimate on coloured fills, which these shells
// no longer use for text.
const RAW_TEXT_CLASS = /(?:^|[\s:])text-(?:white|slate-\d{2,3})(?=[\s"]|$)/;

function StepIcon({ className }: { className?: string }) {
    return <svg className={className} aria-hidden="true" />;
}

function rawTextClasses(root: ParentNode): string[] {
    return Array.from(root.querySelectorAll<HTMLElement>('[class]'))
        .map((element) => element.getAttribute('class') ?? '')
        .filter((className) => RAW_TEXT_CLASS.test(className));
}

describe('shared shell text tokens', () => {
    it('StepIndicator labels and icons use text tokens', () => {
        const { container } = render(
            <StepIndicator
                steps={[
                    { id: 'details', title: 'Details', icon: StepIcon },
                    { id: 'review', title: 'Review', icon: StepIcon },
                ]}
                currentStep={0}
                isStepClickable={(index) => index === 0}
                onStepClick={vi.fn()}
            />,
        );

        expect(rawTextClasses(container)).toEqual([]);
        expect(screen.getByText('Details')).toHaveClass('text-foreground');
        expect(screen.getByText('Review')).toHaveClass('text-muted-foreground');
    });

    it('ReadAccessDeniedState heading and description use text tokens', () => {
        const { container } = render(<ReadAccessDeniedState />);

        expect(rawTextClasses(container)).toEqual([]);
        expect(screen.getByRole('heading', { level: 2 })).toHaveClass('text-foreground');
    });

    it('archive ConfirmDialog title, labels and reason field use text tokens', () => {
        render(
            <ConfirmDialog
                isOpen
                onClose={vi.fn()}
                onConfirm={vi.fn(() => Promise.resolve(undefined))}
                intent="archive"
                entityLabel="Risk"
                entityName="Vendor outage"
                reason="required"
            />,
        );

        const dialog = screen.getByRole('alertdialog');
        // D5 / DS-08: DialogShell v2's themed surface; the header, body and footer
        // carry their own padding, so the surface itself is never padded.
        expect(dialog).toHaveClass('bg-popover', 'text-popover-foreground');
        expect(dialog.className).not.toMatch(/(?:^|\s)!?p-\d|glass-card/);
        expect(rawTextClasses(dialog)).toEqual([]);
        expect(screen.getByText('Vendor outage')).toHaveClass('text-foreground');
        expect(screen.getByRole('textbox')).toHaveClass('text-foreground', 'placeholder:text-muted-foreground');
    });

    it('SortableTable empty message renders the shared EmptyState on theme text tokens (#188 C1-S5)', () => {
        const columns: Column<{ id: number }>[] = [{ key: 'id', label: 'ID', render: (row) => row.id }];
        render(
            <MemoryRouter>
                <SortableTable data={[]} columns={columns} keyExtractor={(row) => row.id} emptyMessage="Nothing here" />
            </MemoryRouter>,
        );

        // The table's empty state is the shared `EmptyState` (its `section` layout owns the footprint):
        // a polite status whose title sits on the foreground token and whose icon is muted.
        const status = screen.getByRole('status');
        expect(within(status).getByText('Nothing here')).toHaveClass('text-foreground');
        expect(status.querySelector('svg')).toHaveClass('text-muted-foreground');
    });
});
