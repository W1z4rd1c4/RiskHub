import { render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { VendorDerivedSection } from '@/pages/vendors/VendorDerivedSection';
import type { VendorDerived } from '@/types/vendor';

vi.mock('@/i18n/hooks', () => ({
    useTranslation: () => ({
        t: (key: string, options?: { defaultValue?: string }) => ({
            'vendors:values.tier.critical': 'Critical provider',
            'vendors:values.tier.standard': 'Standard provider',
            'vendors:values.max_criticality.critical': 'Critical',
            'vendors:values.cif.yes': 'Yes',
            'vendors:values.cif_chain.yes': 'Yes',
            'vendors:values.country_category.domestic': 'Domestic',
            'vendors:values.chain_level.A': 'Own links',
            'vendors:values.replaceability.not_substitutable': 'Not substitutable',
            'form.register.fields.ex_ante_assessment_date': 'Ex-ante assessment date',
        })[key] ?? options?.defaultValue ?? key,
        i18n: { language: 'en' },
    }),
}));

function sampleDerived(overrides: Partial<VendorDerived> = {}): VendorDerived {
    return {
        country_category: 'domestic',
        cif: 'yes',
        linked_asset_count: 2,
        linked_process_count: 3,
        cif_process_count: 2,
        h_rank: 4,
        max_criticality: 'critical',
        tier: 'critical',
        cif_chain: 'yes',
        chain_level: 'A',
        direct_sub_provider_names: ['CLOUD OPS s.r.o.'],
        direct_sub_provider_count: 1,
        significance_outcome: 'no',
        main_contract_reference: 'DEMO-001',
        main_contract_arrangement_type: 'overarching_master',
        main_contract_start_date: '2021-02-01',
        main_contract_end_date: '9999-12-31',
        contract_count: 1,
        main_contract_count: 1,
        is_complete: false,
        inputs: {
            country: 'CZ',
            substitutability: 'not_substitutable',
            exit_plan_state: 'review_required',
            ex_ante_assessment_date: null,
            cif_asset_link_count: 2,
            cif_process_link_count: 0,
            tier_cif_chain: true,
            tier_max_rank_at_least_high: true,
            tier_substitutability_match: true,
            cloud_service_link_count: 0,
            manual_process_link_count: 1,
            transitive_process_pair_count: 2,
            missing_for_completeness: ['ex_ante_assessment_date'],
        },
        transitive_process_links: [
            {
                process_id: 7,
                process_name: 'Zadání požadavku – Online',
                process_cif: 'yes',
                process_criticality: 'critical',
                vendor_id: 4,
                vendor_name: 'Demo Vendor',
                via_asset_id: 11,
                via_asset_name: 'DemoCore',
            },
        ],
        ...overrides,
    };
}

describe('Vendor derived section (engine block, #49)', () => {
    it('renders canonical derived codes as localized labels', () => {
        render(<VendorDerivedSection derived={sampleDerived()} />);
        expect(screen.getByTestId('vendor-derived-tier')).toHaveTextContent('Critical provider');
        expect(screen.getByTestId('vendor-derived-cif')).toHaveTextContent('Yes');
        expect(screen.getByTestId('vendor-derived-cif-chain')).toHaveTextContent('Yes');
        // max_krit + the transitive row's process class use the shared TridyKrit pill.
        expect(screen.getAllByText('Critical')).toHaveLength(2);
    });

    it('renders the completeness state and the missing-field explain list', () => {
        render(<VendorDerivedSection derived={sampleDerived()} />);
        expect(screen.getByTestId('vendor-derived-completeness')).toHaveTextContent(
            'derived.incomplete',
        );
        // GAP-D-02: the missing column codes read as their form labels, never snake_case.
        expect(screen.getByTestId('vendor-derived-missing')).toHaveTextContent(
            'Ex-ante assessment date',
        );
        expect(screen.getByTestId('vendor-derived-missing')).not.toHaveTextContent('ex_ante_assessment_date');
    });

    it('humanizes a missing column code without a form label', () => {
        render(
            <VendorDerivedSection
                derived={sampleDerived({
                    inputs: { ...sampleDerived().inputs, missing_for_completeness: ['main_contract_start_date'] },
                })}
            />,
        );
        expect(screen.getByTestId('vendor-derived-missing')).toHaveTextContent('Main contract start date');
    });

    it('renders the derived transitive process rows read-only, with the via-asset', () => {
        render(<VendorDerivedSection derived={sampleDerived()} />);
        const row = screen.getByTestId('vendor-derived-transitive-row-0');
        expect(row).toHaveTextContent('Zadání požadavku – Online');
        expect(row).toHaveTextContent('DemoCore');
        // Read-only: the section renders no inputs or buttons.
        expect(screen.getByTestId('vendor-derived-section').querySelector('input')).toBeNull();
        expect(screen.getByTestId('vendor-derived-section').querySelector('button')).toBeNull();
    });

    it('shows the empty state when no transitive pairs exist and blanks the rank-0 class', () => {
        render(
            <VendorDerivedSection
                derived={sampleDerived({
                    transitive_process_links: [],
                    max_criticality: null,
                    h_rank: 0,
                    tier: 'standard',
                })}
            />,
        );
        // #191: a genuine empty sub-section is the shared EmptyState inside its own block; it is part
        // of the loaded record, so a static block, not a live region (C2-g5).
        const empty = within(screen.getByTestId('vendor-derived-transitive')).getByTestId('vendor-derived-transitive-empty');
        expect(empty).toHaveTextContent('derived.transitive.empty');
        expect(empty).toHaveAttribute('data-kind', 'no-data');
        expect(screen.queryByRole('status')).not.toBeInTheDocument();
        expect(screen.getByTestId('vendor-derived-tier')).toHaveTextContent('Standard provider');
        // MAXIFS-empty -> 0 -> the workbook's blank class renders as a dash.
        expect(screen.getAllByText('—').length).toBeGreaterThan(0);
        expect(screen.queryByText('Critical')).not.toBeInTheDocument();
    });
});
