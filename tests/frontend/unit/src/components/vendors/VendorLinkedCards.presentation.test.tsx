import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import { ControlGaugeCard } from '@/components/controls/ControlGaugeCard';
import { VendorLinkedKRIsTab } from '@/components/vendors/VendorLinkedKRIsTab';
import { VendorLinkedRiskCard } from '@/components/vendors/VendorLinkedRiskCard';
import type { LinkedKRI } from '@/types/vendorLink';

vi.mock('@/i18n/hooks', () => ({
    useTranslation: () => ({
        t: (key: string) => key,
    }),
    useFormat: () => ({ metric: (value: number) => String(value) }),
}));

const linkApiMocks = vi.hoisted(() => ({ getLinkedKRIs: vi.fn() }));
vi.mock('@/services/vendorLinkApi', () => ({ vendorLinkApi: linkApiMocks }));
vi.mock('@/components/LinkManagementDialog', () => ({ LinkManagementDialog: () => null }));

vi.mock('@/hooks/useRiskHubConfig', () => ({
    useRiskTypes: () => ({
        getColor: () => '#3b82f6',
        getDisplayName: () => 'Operational',
    }),
    useRiskThresholds: () => ({
        // D1: the linked-risk scores render as SeverityBadges on the configured bands.
        getSeverityBand: (score: number) => (score >= 12 ? 'high' : 'medium'),
    }),
}));

describe('vendor linked cards', () => {
    it('keeps linked cards keyboard-focusable and natively activatable', async () => {
        const user = userEvent.setup({ delay: null });
        const onControlClick = vi.fn();
        const onRiskClick = vi.fn();

        render(
            <>
                <ControlGaugeCard
                    department="Operations"
                    control={{
                        name: 'Access review',
                        frequency: 'monthly',
                        risk_level: 3,
                        monitoring_status: 'passed',
                    }}
                    onClick={onControlClick}
                />
                <VendorLinkedRiskCard
                    risk={{
                        id: 12,
                        risk_id_code: 'R-0012',
                        name: 'Identity compromise',
                        process: 'Identity governance',
                        gross_score: 12,
                        net_score: 8,
                        is_priority: false,
                    }}
                    onClick={onRiskClick}
                />
            </>,
        );

        const controlCard = screen.getByRole('button', { name: 'Access review' });
        // The business identifier is part of the action's name (#188 identity rule).
        // D1: the risk code is the action's description, never part of its name.
        const riskCard = screen.getByRole('button', { name: 'Identity compromise' });
        expect(riskCard).toHaveAccessibleDescription('R-0012');

        await user.tab();
        expect(controlCard).toHaveFocus();
        await user.keyboard('{Enter}');
        await user.tab();
        expect(riskCard).toHaveFocus();
        await user.keyboard(' ');
        expect(onControlClick).toHaveBeenCalledOnce();
        expect(onRiskClick).toHaveBeenCalledOnce();
    });

    it('renders each card as a titled article with D1 score badges and an archived status when archived (D13, GAP-D-14)', () => {
        render(
            <>
                <ControlGaugeCard
                    lifecycle="archived"
                    titleAs="h4"
                    department={null}
                    control={{
                        name: 'Backup test',
                        frequency: 'monthly',
                        risk_level: 2,
                        monitoring_status: 'passed',
                    }}
                />
                <VendorLinkedRiskCard
                    archived
                    risk={{
                        id: 22,
                        risk_id_code: 'R-0022',
                        name: 'Ransomware',
                        process: 'Operations',
                        gross_score: 12,
                        net_score: 8,
                        is_priority: false,
                    }}
                />
            </>,
        );

        const articles = screen.getAllByRole('article');
        expect(articles).toHaveLength(2);
        expect(screen.getByRole('article', { name: 'Backup test' })).toBeInTheDocument();
        expect(screen.getByRole('heading', { level: 4, name: 'Backup test' })).toBeInTheDocument();
        // D1 (#185/#188): the risk code is its own element, never concatenated into the card title.
        expect(screen.getByRole('article', { name: 'Ransomware' })).toBeInTheDocument();
        const riskHeading = screen.getByRole('heading', { level: 4, name: 'Ransomware' });
        const riskCode = screen.getByText('R-0022');
        expect(riskHeading).not.toHaveTextContent('R-0022');
        expect(riskHeading.contains(riskCode)).toBe(false);
        // A missing department is stated, not dropped (control and risk card alike).
        expect(within(screen.getByRole('article', { name: 'Backup test' })).getByText('common:fallbacks.not_available')).toBeInTheDocument();
        expect(screen.getByText('controls:status.archived')).toHaveAttribute('data-tone', 'neutral');
        expect(screen.getByText('risks:status.archived')).toHaveAttribute('data-tone', 'neutral');
        expect(screen.getByText('common:labels.gross: 12')).toHaveAttribute('data-severity', 'high');
        expect(screen.getByText('common:labels.net: 8')).toHaveAttribute('data-severity', 'medium');
        for (const article of articles) {
            expect(article.className).not.toMatch(/(?:^|\s)opacity-/);
        }
    });

    it('states the archived status on a Vendor\'s archived linked KRI, and only there (C1-P3)', async () => {
        const kri = (id: number, metricName: string, isArchived: boolean): LinkedKRI => ({
            id,
            risk_id: 1,
            metric_name: metricName,
            description: '',
            current_value: 5,
            lower_limit: 1,
            upper_limit: 10,
            unit: 'count',
            frequency: 'monthly',
            monitoring_status: 'optimal',
            is_archived: isArchived,
        });
        linkApiMocks.getLinkedKRIs.mockResolvedValue([kri(1, 'Open incidents', false), kri(2, 'Retired metric', true)]);

        render(
            <MemoryRouter>
                <VendorLinkedKRIsTab
                    vendorId={7}
                    canCreateKri={false}
                    canEdit={false}
                    protectedChangeRequiresApproval={false}
                    onAddKri={vi.fn()}
                    onNavigateToKri={vi.fn()}
                />
            </MemoryRouter>,
        );

        const archivedCard = await screen.findByRole('article', { name: 'Retired metric' });
        const activeCard = screen.getByRole('article', { name: 'Open incidents' });
        expect(within(archivedCard).getByText('kris:filters.archived')).toHaveAttribute('data-tone', 'neutral');
        expect(archivedCard).toHaveAttribute('data-archived', 'true');
        expect(within(activeCard).queryByText('kris:filters.archived')).not.toBeInTheDocument();
        // The archived group sits under its own group heading, so its card titles are level 4.
        expect(within(archivedCard).getByRole('heading', { level: 4, name: 'Retired metric' })).toBeInTheDocument();
    });
});
