import { describe, expect, it } from 'vitest';

import { KRIVendorSelector } from '@/components/kri/KRIVendorSelector';
import { renderWithoutProviders, screen } from '@test/render';

/**
 * #181 criterion 3 / ui README typography roles (R2-S1): the "Linked vendors" caption names
 * the vendor search control (aria-labelledby), so it is a form label: the field-label role
 * (`text-sm font-medium`, sentence case), never the 11px uppercase `.text-eyebrow` that
 * ADR-015 D6 reserves for eyebrow labels.
 */
describe('KRIVendorSelector label typography', () => {
    it('names the vendor search with a sentence-case form label, not an eyebrow', () => {
        renderWithoutProviders(
            <KRIVendorSelector
                vendors={[{ id: 1, name: 'Acme Hosting' }]}
                selectedVendorIds={[]}
                onChange={() => undefined}
                search=""
                onSearchChange={() => undefined}
            />,
        );

        const search = screen.getByRole('textbox', { name: 'Linked vendors' });
        const labelId = search.getAttribute('aria-labelledby');
        expect(labelId).toBeTruthy();
        const label = document.getElementById(labelId!);
        expect(label).toHaveTextContent(/^Linked vendors$/);
        expect(label).toHaveClass('text-sm', 'font-medium');
        expect(label).not.toHaveClass('text-eyebrow');
        expect(label).not.toHaveClass('uppercase');
    });
});
