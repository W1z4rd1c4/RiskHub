import { AnimatePresence, motion } from 'framer-motion';

import { useTranslation } from '@/i18n/hooks';
import { useMotionTransition } from '@/lib/motion';
import { Spinner } from '@/components/ui/state';
import { Card } from '@/components/ui/card';

interface ControlRiskLoadingOverlayProps {
    isVisible: boolean;
}

/** Non-modal busy overlay shown while a linked risk is being fetched. */
export function ControlRiskLoadingOverlay({ isVisible }: ControlRiskLoadingOverlayProps) {
    const { t } = useTranslation('controls');
    const overlayTransition = useMotionTransition('overlay');

    return (
        <AnimatePresence>
            {isVisible ? (
                <motion.div
                    initial={{ opacity: 1 }}
                    animate={{ opacity: 1 }}
                    exit={{ opacity: 0 }}
                    transition={overlayTransition}
                    role="status"
                    aria-busy="true"
                    className="fixed inset-0 z-modal-overlay flex items-center justify-center bg-overlay backdrop-blur-[2px]"
                >
                    <Card className="shadow-2xl flex flex-col items-center gap-4">
                        <Spinner size="lg" />
                        <p className="text-eyebrow">
                            {t('detail.fetching_risk_details')}
                        </p>
                    </Card>
                </motion.div>
            ) : null}
        </AnimatePresence>
    );
}
