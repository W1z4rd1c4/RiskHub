import { motion } from 'framer-motion';
import { Handshake } from 'lucide-react';

import { Badge, SeverityBadge } from '@/components/ui/badge';
import { CardHeader } from '@/components/ui/card';
import { RelatedRecordSummary } from '@/components/ui/related-record-summary';
import { useTranslation } from '@/i18n/hooks';
import { ordinalSeverityBand } from '@/lib/severity';
import type { Vendor } from '@/types/vendor';

interface RiskLinkedVendorsSectionProps {
    linkedVendors: Vendor[];
    onNavigateToVendor: (vendorId: number) => void;
}

export function RiskLinkedVendorsSection({
    linkedVendors,
    onNavigateToVendor,
}: RiskLinkedVendorsSectionProps) {
    const { t } = useTranslation(['risks', 'common']);

    return (
        <motion.div
            initial={{ opacity: 1, x: -20 }}
            animate={{ opacity: 1, x: 0 }}
            className="glass-card"
        >
            <CardHeader icon={Handshake} title={t('overview.linked_vendors', { ns: 'risks' })} divider />

            {linkedVendors.length === 0 ? (
                <div className="py-10 text-center border-2 border-dashed border-border rounded-2xl">
                    <p className="text-xs text-muted-foreground font-medium">{t('overview.no_vendors_linked', { ns: 'risks' })}</p>
                </div>
            ) : (
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
                    {linkedVendors.map((vendor) => (
                        <RelatedRecordSummary
                            key={vendor.id}
                            kind={t('common:labels.vendor')}
                            title={vendor.name}
                            statuses={(
                                <>
                                    <SeverityBadge
                                        band={ordinalSeverityBand(vendor.risk_score_1_5)}
                                        title={t('overview.vendor_risk_score', { ns: 'risks', score: vendor.risk_score_1_5 })}
                                        label={t('overview.score_of_five', { ns: 'risks', score: vendor.risk_score_1_5 })}
                                    />
                                    {vendor.dora_relevant ? <Badge tone="info">DORA</Badge> : null}
                                    {vendor.supports_important_core_insurance_function ? (
                                        <Badge tone="success">{t('overview.core_function_badge', { ns: 'risks' })}</Badge>
                                    ) : null}
                                </>
                            )}
                            metadata={[{
                                id: 'department',
                                label: t('common:labels.department'),
                                value: vendor.department_name || t('common:fallbacks.unassigned'),
                            }]}
                            action={{ onActivate: () => onNavigateToVendor(vendor.id) }}
                        />
                    ))}
                </div>
            )}
        </motion.div>
    );
}
