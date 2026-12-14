import { Star } from 'lucide-react';

import { Badge, SeverityBadge } from '@/components/ui/badge';
import { RelatedRecordSummary } from '@/components/ui/related-record-summary';
import { RiskTypeBadge } from '@/components/ui/RiskTypeBadge';
import { useRiskTypes, useRiskThresholds } from '@/hooks/useRiskHubConfig';
import { useTranslation } from '@/i18n/hooks';
import type { LinkedRisk } from '@/types/vendorLink';

interface VendorLinkedRiskCardProps {
    risk: LinkedRisk;
    /** Card of the archived group: carries an Archived status instead of a dimmed group (GAP-D-14). */
    archived?: boolean;
    onClick?: () => void;
}

/**
 * A linked risk on the vendor page as a compact `RelatedRecordSummary` (#188):
 * the risk code and name are the card's one action; risk type, priority and the
 * gross/net D1 severity badges (configured thresholds, ADR-008) are its statuses.
 */
export function VendorLinkedRiskCard({ risk, archived = false, onClick }: VendorLinkedRiskCardProps) {
    const { t } = useTranslation(['common', 'risks']);
    const { getColor, getDisplayName } = useRiskTypes();
    const { getSeverityBand } = useRiskThresholds();
    const riskType = risk.risk_type || 'operational';
    const grossScore = risk.gross_score ?? 0;
    const netScore = risk.net_score ?? 0;

    return (
        <RelatedRecordSummary
            kind={t('common:labels.risk')}
            identifier={risk.risk_id_code}
            title={risk.name}
            titleAs={archived ? 'h4' : 'h3'}
            archivedLabel={archived ? t('risks:status.archived') : undefined}
            statuses={(
                <>
                    <RiskTypeBadge label={getDisplayName(riskType)} color={getColor(riskType)} />
                    {risk.is_priority ? (
                        <Badge tone="warning" icon={Star}>{t('risks:fields.is_priority')}</Badge>
                    ) : null}
                    <SeverityBadge band={getSeverityBand(grossScore)} label={`${t('common:labels.gross')}: ${grossScore}`} />
                    <SeverityBadge band={getSeverityBand(netScore)} label={`${t('common:labels.net')}: ${netScore}`} />
                </>
            )}
            metadata={[
                { id: 'process', label: t('common:labels.process'), value: risk.process },
                {
                    id: 'department',
                    label: t('common:labels.department'),
                    value: risk.department_name || t('common:fallbacks.not_available'),
                },
                ...(risk.category ? [{ id: 'category', label: t('common:labels.category'), value: risk.category }] : []),
            ]}
            action={onClick ? { onActivate: onClick } : undefined}
        />
    );
}
