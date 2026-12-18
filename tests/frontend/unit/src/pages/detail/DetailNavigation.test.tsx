import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import { DetailSection } from '@/pages/detail/DetailSection';
import { DetailSectionNav } from '@/pages/detail/DetailSectionNav';
import { RelatedRegisterName } from '@/pages/detail/RelatedRegisterName';
import { useRecordBack } from '@/pages/shared/useRecordBack';
import { renderWithoutProviders as render, screen, userEvent } from '@test/render';

function RelatedAsset() {
    const back = useRecordBack('/assets', 'Asset register');
    return <button type="button" onClick={back.onClick}>{back.label}</button>;
}

const props = {
    from: 'processes',
    resource: 'assets',
    name: 'Cash desk',
    fallback: 'Unknown asset',
    rowKey: 'cash-desk',
    recordId: 54,
} as const;

function Process() {
    const { search } = useLocation();
    return (
        <div>
            <span>{search}</span>
            <RelatedRegisterName {...props} access={{ isPlatformAdmin: false, can: () => true }} />
        </div>
    );
}

describe('Detail navigation', () => {
    it('only offers mounted sections and moves keyboard focus to the selected heading', async () => {
        const user = userEvent.setup({ delay: null });
        render(
            <>
                <DetailSectionNav sections={[
                    ['ownership', 'Owners'],
                    ['derived', 'Calculations', false],
                    ['links', 'Dependencies'],
                ]} />
                <DetailSection id="ownership" title="Owner information">Owner</DetailSection>
                <DetailSection id="links" title="Linked records">Links</DetailSection>
            </>,
        );
        const target = document.getElementById('links')!;
        const scroll = vi.fn();
        target.scrollIntoView = scroll;
        expect(screen.queryByRole('button', { name: 'Calculations' })).not.toBeInTheDocument();
        const jump = screen.getByRole('button', { name: 'Dependencies' });
        expect(jump).toHaveAttribute('aria-controls', 'links');
        jump.focus();
        await user.keyboard('{Enter}');
        expect(screen.getByRole('heading', { name: 'Linked records' })).toHaveFocus();
        expect(scroll).toHaveBeenCalledWith({ block: 'start' });
    });

    it('keeps an unresolved or restricted target readable without offering a detail route', () => {
        const can = vi.fn(() => false);
        const { rerender } = render(<RelatedRegisterName {...props} access={{ isPlatformAdmin: false, can }} />);
        expect(can).toHaveBeenCalledWith('read', 'assets');
        expect(screen.getByText('Cash desk')).toBeVisible();
        expect(screen.queryByRole('link')).toBeNull();

        rerender(<RelatedRegisterName {...props} name={null} access={{ isPlatformAdmin: false, can: () => true }} />);
        expect(screen.getByText('Unknown asset')).toBeVisible();
        expect(screen.queryByText(/54/)).toBeNull();
        expect(screen.queryByRole('link')).toBeNull();

        rerender(<RelatedRegisterName {...props} access={{ isPlatformAdmin: true, can: () => true }} />);
        expect(screen.queryByRole('link')).toBeNull();
    });

    it('links by the supplied record name and returns to the existing detail including its filters', async () => {
        const user = userEvent.setup({ delay: null });
        render(
            <MemoryRouter initialEntries={['/processes/7?return_to=%2Fprocesses%3Fpage%3D2']}>
                <Routes>
                    <Route path="/processes/7" element={<Process />} />
                    <Route path="/assets/54" element={<RelatedAsset />} />
                </Routes>
            </MemoryRouter>,
        );
        const link = screen.getByRole('link', { name: 'Cash desk' });
        expect(link).toHaveAttribute('href', '/assets/54');
        await user.click(link);
        await user.click(screen.getByRole('button', { name: 'Back to process' }));
        expect(screen.getByText('?return_to=%2Fprocesses%3Fpage%3D2')).toBeVisible();
    });
});
