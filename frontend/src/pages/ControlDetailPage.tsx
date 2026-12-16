import { useCallback } from 'react';
import { useParams, useNavigate, useSearchParams } from 'react-router-dom';
import {
    Archive,
    History,
    Plus,
    Target,
    RotateCcw
} from 'lucide-react';
import { controlApi } from '@/services/controlApi';
import type { Control } from '@/types/control';
import { ExecutionHistory } from '@/components/executions/ExecutionHistory';
import { ExecutionLogModal } from '@/components/executions/ExecutionLogModal';
import { ConfirmDialog } from '@/components/ConfirmDialog';
import { ApprovalQueuedNotice } from '@/components/approvals/ApprovalQueuedNotice';
import { PageContainer } from '@/components/layout/PageContainer';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardHeader } from '@/components/ui/card';
import { TabList, TabPanel } from '@/components/ui/tabs';
import { ControlRiskLoadingOverlay } from '@/components/controls/ControlRiskLoadingOverlay';
import { translateUiMessage, useTranslation } from '@/i18n/hooks';
import { PendingChangeBadge } from '@/components/approvals/PendingChangeBadge';
import { canArchive, pendingChangeKind, resolveCapabilityFlag } from '@/lib/capabilities';
import { getControlMonitoringMeta } from '@/lib/monitoringStatus';
import { ControlDetailOverviewTab } from '@/pages/controls/ControlDetailOverviewTab';
import { ContextualIssueAction } from '@/pages/detail/ContextualIssueAction';
import { DetailActionBanner } from '@/pages/detail/DetailActionBanner';
import { DetailLoadUnavailableState, DetailStaleWarning } from '@/pages/detail/DetailLoadState';
import { DetailEditButton } from '@/pages/detail/DetailEditButton';
import { EntityDetailHeader } from '@/pages/detail/EntityDetailHeader';
import { useDetailQuery } from '@/pages/detail/useDetailQuery';
import { useControlDetailWorkflow } from '@/pages/controls/useControlDetailWorkflow';
import { CONTROL_STATUS_LABEL_KEYS, getControlDisplayStatus, getControlStatusColor } from '@/pages/controls/controlsPagePresentation';
import { useRecordBack } from '@/pages/shared/useRecordBack';
import { appendRegisterReturnTo, resolveRegisterReturnTo } from '@/pages/shared/registerReturnContext';
import { LoadingState } from '@/components/ui/state';

const CONTROL_TABS_ID_PREFIX = 'control-detail';

export function ControlDetailPage() {
    const { id } = useParams<{ id: string }>();
    return <ControlDetailRoute key={id ?? 'invalid'} rawId={id} />;
}

function ControlDetailRoute({ rawId }: { rawId: string | undefined }) {
    const navigate = useNavigate();
    const [searchParams] = useSearchParams();
    const returnTo = resolveRegisterReturnTo(searchParams.get('return_to'), '/controls');
    const { t } = useTranslation(['common', 'controls', 'errorKeys']);
    const back = useRecordBack(returnTo, t('controls:detail.back_to_catalog'));
    const { t: tIssues } = useTranslation('issues');
    const loadControl = useCallback(
        (controlId: number, signal?: AbortSignal) => controlApi.getControl(controlId, { signal }),
        [],
    );
    const {
        isRetrying,
        loadOutcome,
        refetch: fetchControl,
        resource: control,
        resourceId: controlId,
    } = useDetailQuery<Control>({
        entity: 'control',
        rawId,
        load: loadControl,
    });

    const workflow = useControlDetailWorkflow({ control, controlId, fetchControl, navigate, returnTo });

    if (loadOutcome === 'loading') {
        return (
            <LoadingState layout="page" label={t('loading.control_data')} />
        );
    }

    if (loadOutcome === 'unavailable' || !control) {
        return (
            <DetailLoadUnavailableState
                backLabel={back.label}
                isRetrying={isRetrying}
                onBack={back.onClick}
                onRetry={controlId === null ? undefined : () => void fetchControl()}
            />
        );
    }

    const activeLinkedRisks = workflow.linkedRisks.filter((link) => !link.risk?.is_archived);
    const archivedLinkedRisks = workflow.linkedRisks.filter((link) => link.risk?.is_archived);
    const displayStatus = getControlDisplayStatus(control);
    const pending = pendingChangeKind(control.capabilities);
    const pendingLabel = pending ? t(`common:approval.pending.${pending}`) : null;
    const monitoring = getControlMonitoringMeta(control.monitoring_status);
    const MonitoringIcon = monitoring.icon;
    const canUpdateControl = resolveCapabilityFlag(control.capabilities, 'can_update');
    const canArchiveControl = canArchive(control.capabilities);
    const canRestoreControl = resolveCapabilityFlag(control.capabilities, 'can_restore');
    const canLogExecution = resolveCapabilityFlag(control.capabilities, 'can_log_execution');
    const canLinkRisk = resolveCapabilityFlag(control.capabilities, 'can_link_risk');
    const canUnlinkRisk = resolveCapabilityFlag(control.capabilities, 'can_unlink_risk');
    const canCreateIssue = resolveCapabilityFlag(control.capabilities, 'can_create_issue');
    const actionMessageText = (key: string) => translateUiMessage(t, key);

    return (
        <PageContainer>
            {loadOutcome === 'stale-with-error' ? (
                <DetailStaleWarning isRetrying={isRetrying} onRetry={() => void fetchControl()} />
            ) : null}
            <ApprovalQueuedNotice />
            {/* Approval/Error Message Banner */}
            {workflow.approvalMessage && (
                <DetailActionBanner
                    approvalsLabel={t('navigation:tabs.approvals')}
                    message={workflow.approvalMessage}
                    messageText={actionMessageText(workflow.approvalMessage.key)}
                    onClose={() => workflow.setApprovalMessage(null)}
                    onNavigateApprovals={() => navigate('/approvals')}
                    pendingText={t('controls:detail.view_pending_approvals')}
                    sectionSuffix={t('controls:detail.section_suffix')}
                />
            )}

            <EntityDetailHeader
                back={back}
                breadcrumbs={[{ label: t('navigation:sidebar.controls'), to: returnTo }, { label: control.name }]}
                title={control.name}
                statuses={(
                    <>
                        <Badge className={getControlStatusColor(displayStatus)} data-status={displayStatus}>
                            {t(CONTROL_STATUS_LABEL_KEYS[displayStatus])}
                        </Badge>
                        {pendingLabel && <PendingChangeBadge label={pendingLabel} />}
                        <Badge icon={MonitoringIcon} className={monitoring.badgeClassName}>
                            {t(monitoring.labelKey)}
                        </Badge>
                    </>
                )}
                description={control.description}
                actions={(
                    <>
                    {/* Edit button: show for controls:write OR control owner */}
                    {canUpdateControl && (
                        <DetailEditButton
                            label={t('controls:edit_control')}
                            onClick={() => navigate(appendRegisterReturnTo(`/controls/${control.id}/edit`, returnTo))}
                        />
                    )}
                    <ContextualIssueAction
                        buttonLabel={tIssues('actions.new_issue')}
                        canCreateIssue={canCreateIssue}
                        contextEntityId={control.id}
                        contextEntityLabel={control.name}
                        contextEntityType="control"
                        isOpen={workflow.isIssueModalOpen}
                        onClose={() => workflow.setIsIssueModalOpen(false)}
                        onCreated={(issue) => navigate(`/issues/${issue.id}`)}
                        onOpen={() => workflow.setIsIssueModalOpen(true)}
                    />
                    {control.is_archived ? (
                        canRestoreControl && <Button
                            type="button"
                            variant="outline"
                            onClick={workflow.handleRestore}
                        >
                            <RotateCcw aria-hidden="true" />
                            {t('controls:actions.unarchive')}
                        </Button>
                    ) : (
                        canArchiveControl && <Button
                            type="button"
                            variant="destructive"
                            onClick={() => workflow.setIsArchiveDialogOpen(true)}
                        >
                            <Archive aria-hidden="true" />
                            {t('actions.archive')}
                        </Button>
                    )}
                    </>
                )}
            />

            <TabList
                tabs={[
                    { id: 'overview', label: t('controls:tabs.overview'), icon: Target },
                    { id: 'history', label: t('controls:detail.execution_history'), icon: History },
                ]}
                activeTab={workflow.activeTab}
                onChange={workflow.setActiveTab}
                idPrefix={CONTROL_TABS_ID_PREFIX}
                ariaLabel={control.name}
            />

            {/* Overview Tab */}
            <TabPanel tab="overview" activeTab={workflow.activeTab} idPrefix={CONTROL_TABS_ID_PREFIX}>
                {workflow.activeTab === 'overview' && <ControlDetailOverviewTab
                    control={control}
                    t={t}
                    linkedRisks={workflow.linkedRisks}
                    activeLinkedRisks={activeLinkedRisks}
                    archivedLinkedRisks={archivedLinkedRisks}
                    canLinkRisk={canLinkRisk}
                    canUnlinkRisk={canUnlinkRisk}
                    linkErrorKey={workflow.linkErrorKey}
                    linkedRisksErrorKey={workflow.linkedRisksErrorKey}
                    linkedRisksOutcome={workflow.linkedRisksOutcome}
                    isLinkDialogOpen={workflow.isLinkDialogOpen}
                    selectedRisk={workflow.selectedRisk}
                    isRiskModalOpen={workflow.isRiskModalOpen}
                    onOpenLinkDialog={() => workflow.setIsLinkDialogOpen(true)}
                    onCloseLinkDialog={() => workflow.setIsLinkDialogOpen(false)}
                    onLinkRisk={workflow.handleLinkRisk}
                    onUnlinkRisk={workflow.handleUnlinkRisk}
                    onRiskClick={workflow.handleRiskClick}
                    onCloseRiskModal={workflow.closeRiskModal}
                    onRetryLinkedRisks={() => void workflow.retryLinkedRisks()}
                />}
            </TabPanel>

            {/* History Tab */}
            <TabPanel tab="history" activeTab={workflow.activeTab} idPrefix={CONTROL_TABS_ID_PREFIX}>
                {workflow.activeTab === 'history' && <Card>
                    <CardHeader
                        icon={History}
                        title={t('controls:detail.execution_audit_trail')}
                        divider
                        actions={canLogExecution ? (
                            <Button
                                variant="accent"
                                data-testid="control-log-execution"
                                onClick={() => workflow.setIsLogModalOpen(true)}
                            >
                                <Plus aria-hidden="true" />
                                {t('controls:execution.log_execution')}
                            </Button>
                        ) : undefined}
                    />

                    <ExecutionHistory
                        controlId={control.id}
                        controlName={control.name}
                        canCreateIssue={canCreateIssue}
                        createIssueLabel={tIssues('actions.new_issue')}
                        onIssueCreated={(issue) => navigate(`/issues/${issue.id}`)}
                        refreshKey={workflow.historyKey}
                    />
                </Card>}
            </TabPanel>

            {/* Mounted only while open (PG-22): the modal's dirty-task guard registers a
                route blocker, and a data router runs one blocker at a time, so a closed
                modal must not hold one beside the page's issue quick-create guard. */}
            {workflow.isLogModalOpen && (
                <ExecutionLogModal
                    isOpen
                    onClose={() => workflow.setIsLogModalOpen(false)}
                    controlId={control.id}
                    controlName={control.name}
                    onSuccess={workflow.handleExecutionLogged}
                />
            )}

            {/* Archive confirmation (D10, PM-1): the control archive API records
                a required reason; a failure stays inside the open dialog. */}
            <ConfirmDialog
                isOpen={workflow.isArchiveDialogOpen}
                onClose={() => workflow.setIsArchiveDialogOpen(false)}
                onConfirm={workflow.handleArchive}
                intent="archive"
                message={pendingLabel ? `${pendingLabel}\n${t('common:confirmation.archive_reversible')}` : undefined}
                entityLabel={t('common:labels.control')}
                entityName={control.name}
                reason="required"
                reasonPlaceholder={t('common:labels.archive_reason_placeholder')}
            />

            <ControlRiskLoadingOverlay isVisible={workflow.isLoadingRisk} />
        </PageContainer>
    );
}

export default ControlDetailPage;
