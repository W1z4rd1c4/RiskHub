import { CheckCircle2 } from 'lucide-react';

import { ControlGaugeCard } from '@/components/controls/ControlGaugeCard';
import { vendorLinkApi } from '@/services/vendorLinkApi';
import type { LinkedControl } from '@/types/vendorLink';

import {
    VendorLinkedEntitiesTab,
    type VendorLinkedRegionSummary,
} from './VendorLinkedEntitiesTab';

const controlsAdapter = {
    errorLogPrefix: 'Failed to load linked controls:',
    fetch: (vendorId: number) => vendorLinkApi.getLinkedControls(vendorId),
    isArchived: (control: LinkedControl) => Boolean(control.is_archived),
    link: (vendorId: number, controlId: number, requestReason?: string) =>
        vendorLinkApi.linkControl(vendorId, controlId, requestReason),
    toExistingLink: (control: LinkedControl) => ({
        control_id: control.id,
        display_name: control.name,
        effectiveness: 'linked' as const,
        id: control.id,
    }),
    unlink: (vendorId: number, controlId: number, requestReason?: string) =>
        vendorLinkApi.unlinkControl(vendorId, controlId, requestReason),
};

interface VendorLinkedControlsTabProps {
    vendorId: number;
    canCreateControl: boolean;
    canEdit: boolean;
    protectedChangeRequiresApproval: boolean | undefined;
    onAddControl: () => void;
    onNavigateToControl: (controlId: number) => void;
    onCollectionStateChange?: (summary: VendorLinkedRegionSummary) => void;
}

export function VendorLinkedControlsTab({ vendorId, canCreateControl, canEdit, protectedChangeRequiresApproval, onAddControl, onNavigateToControl, onCollectionStateChange }: VendorLinkedControlsTabProps) {
    return (
        <VendorLinkedEntitiesTab
            adapter={controlsAdapter}
            canCreate={canCreateControl}
            canEdit={canEdit}
            protectedChangeRequiresApproval={protectedChangeRequiresApproval}
            i18nKeys={{ addAction: 'links.actions.add_control', archived: 'links.archived_controls', dialogTitle: 'links.dialogs.link_controls_title', empty: 'links.controls.empty', subtitle: 'links.controls.subtitle', tabTitle: 'tabs.linked_controls' }}
            icon={CheckCircle2}
            linkDialogMode="risk-to-control"
            onAdd={onAddControl}
            onCollectionStateChange={onCollectionStateChange}
            onNavigate={onNavigateToControl}
            renderCard={(control, onClick, { archived }) => (
                <ControlGaugeCard
                    key={control.id}
                    control={control}
                    department={control.department_name ?? null}
                    lifecycle={archived ? 'archived' : undefined}
                    titleAs={archived ? 'h4' : 'h3'}
                    onClick={onClick}
                />
            )}
            vendorId={vendorId}
        />
    );
}
