import { useEffect, useMemo } from 'react';
import { useNavigate } from 'react-router-dom';

import { WizardStepFields } from '@/components/ui/WizardStepFields';
import { useDebouncedValue } from '@/hooks/useDebouncedValue';
import { useDirtyTaskGuard } from '@/hooks/useDirtyTaskGuard';
import { translateUiMessage, useTranslation } from '@/i18n/hooks';

import { KriCreateDialogs } from './KriCreateDialogs';
import { KriFormStepContent } from './KriFormStepContent';
import { KriFormErrorBanner, KriFormFooter, KriFormStepIndicator } from './KriFormSteps';
import { KriVendorContextBanner } from './KriVendorContextBanner';
import { buildDepartmentOptions, filterRisksForSelection, getDisplayedRisks, getEffectiveVendorIds, getKnownRisks, getUniqueCategories, getUniqueProcesses, isRiskLinkedToVendor } from './kriForm.selectors';
import type { KRIFormProps } from './kriForm.types';
import { syncSelectedVendorOptions, validateRiskSelection } from './kriForm.utils';
import { createKriFormSnapshot, useKriFormState } from './useKriFormState';
import { useKriDetailValidation } from './useKriDetailValidation';
import { useKriLookups } from './useKriLookups';
import { useKriSubmit } from './useKriSubmit';
import { Card } from '@/components/ui/card';
import type { KRIVendorOption } from '@/components/kri/KRIVendorSelector';

function haveVendorOptionsChanged(left: KRIVendorOption[], right: KRIVendorOption[]): boolean {
    return (
        left.length !== right.length
        || left.some((vendor, index) => (
            vendor.id !== right[index]?.id
            || vendor.name !== right[index]?.name
            || vendor.is_archived !== right[index]?.is_archived
        ))
    );
}

export function KRIFormContainer({
    initialData,
    isEdit = false,
    kriId,
    onSuccess,
    onCancel,
    firstStepBackLabel,
    vendorContext = null,
    initialLinkedVendorIds = [],
}: KRIFormProps) {
    const { t } = useTranslation(['approvals', 'common', 'errorKeys', 'kris']);
    const navigate = useNavigate();
    const state = useKriFormState({ initialData, initialLinkedVendorIds, vendorContext });
    const debouncedRiskSearch = useDebouncedValue(state.riskSearch, 300);
    const debouncedVendorSearch = useDebouncedValue(state.vendorSearch, 300);
    const { selectedVendorOptions, setStatePatch } = state;
    const effectiveVendorIds = useMemo(() => getEffectiveVendorIds(state.selectedVendorIds, vendorContext), [state.selectedVendorIds, vendorContext]);
    const currentSnapshot = createKriFormSnapshot(state.formData, effectiveVendorIds);
    const { acceptCurrentSnapshot, confirmationDialog, requestLocalLeave } = useDirtyTaskGuard({ busy: state.isSubmitting, currentSnapshot });

    const lookups = useKriLookups({
        debouncedRiskSearch,
        debouncedVendorSearch,
        isEdit,
        riskId: state.formData.risk_id,
        selectedCategory: state.selectedCategory,
        selectedDeptId: state.selectedDeptId,
        selectedProcess: state.selectedProcess,
        showOnlyVendorLinkedRisks: state.showOnlyVendorLinkedRisks,
        vendorContext,
    });

    useEffect(() => {
        if (lookups.vendorOptions.length === 0) return;
        const syncedVendorOptions = syncSelectedVendorOptions(
            state.selectedVendorIds,
            selectedVendorOptions,
            lookups.vendorOptions,
        );
        if (haveVendorOptionsChanged(syncedVendorOptions, selectedVendorOptions)) {
            setStatePatch({ selectedVendorOptions: syncedVendorOptions });
        }
    }, [lookups.vendorOptions, selectedVendorOptions, setStatePatch, state.selectedVendorIds]);

    const displayedRisks = useMemo(
        () => getDisplayedRisks({
            showOnlyVendorLinkedRisks: state.showOnlyVendorLinkedRisks,
            vendorContext,
            genericRisks: lookups.genericRisks,
            vendorLinkedRisks: lookups.vendorLinkedRisks,
        }),
        [lookups.genericRisks, lookups.vendorLinkedRisks, state.showOnlyVendorLinkedRisks, vendorContext],
    );
    const knownRisks = useMemo(
        () => getKnownRisks({
            displayedRisks,
            vendorLinkedRisks: lookups.vendorLinkedRisks,
            genericRisks: lookups.genericRisks,
            selectedRiskRecord: lookups.selectedRiskRecord,
        }),
        [displayedRisks, lookups.genericRisks, lookups.selectedRiskRecord, lookups.vendorLinkedRisks],
    );
    const uniqueDepartments = useMemo(() => buildDepartmentOptions(displayedRisks), [displayedRisks]);
    const uniqueProcesses = useMemo(() => getUniqueProcesses(displayedRisks), [displayedRisks]);
    const uniqueCategories = useMemo(() => getUniqueCategories(displayedRisks), [displayedRisks]);
    const filteredRisks = useMemo(
        () => filterRisksForSelection({
            displayedRisks,
            riskSearch: state.riskSearch,
            selectedDeptId: state.selectedDeptId,
            selectedProcess: state.selectedProcess,
            selectedCategory: state.selectedCategory,
            showOnlyVendorLinkedRisks: state.showOnlyVendorLinkedRisks,
            vendorContext,
            vendorLinkedRiskIds: lookups.vendorLinkedRiskIds,
        }),
        [
            displayedRisks,
            lookups.vendorLinkedRiskIds,
            state.riskSearch,
            state.selectedCategory,
            state.selectedDeptId,
            state.selectedProcess,
            state.showOnlyVendorLinkedRisks,
            vendorContext,
        ],
    );
    const selectedRisk = useMemo(() => knownRisks.find((risk) => risk.id === state.formData.risk_id), [knownRisks, state.formData.risk_id]);
    const isSelectedRiskLinkedToVendor = useMemo(() => (
        isRiskLinkedToVendor(state.formData.risk_id, vendorContext, lookups.vendorLinkedRiskIds)
    ), [lookups.vendorLinkedRiskIds, state.formData.risk_id, vendorContext]);

    const visibleError = state.pendingGovernedCreate !== null && state.error !== null ? null : state.error ?? lookups.lookupErrorKey;
    const cancelLabel = firstStepBackLabel ?? t('common:actions.cancel');
    const isLoadingRisks = state.showOnlyVendorLinkedRisks && vendorContext
        ? lookups.isLoadingVendorLinkedRisks : lookups.isLoadingGenericRisks;

    const setFormError = (error: string | null) => setStatePatch({ error });
    const validateStep1 = () => validateRiskSelection(state.formData.risk_id, setFormError, t);
    const { detailErrors, formRef, handleInputChange, validateDetails: validateStep2 } = useKriDetailValidation({
        formData: state.formData,
        setFormError,
        setFormField: state.setFormField,
        t,
    });
    const handleSelectedVendorIdsChange = (vendorIds: number[]) => {
        setStatePatch({
            error: null,
            selectedVendorIds: vendorIds,
            selectedVendorOptions: syncSelectedVendorOptions(vendorIds, selectedVendorOptions, lookups.vendorOptions),
        });
    };
    const cancelForm = () => requestLocalLeave(() => {
        if (onCancel) onCancel();
        else void navigate('/kris');
    });

    const { beginCreate, finalizeCreate, handleSubmit } = useKriSubmit({
        acceptCurrentSnapshot,
        effectiveVendorIds,
        formData: state.formData,
        isEdit,
        isSubmitting: state.isSubmitting,
        isSelectedRiskLinkedToVendor,
        kriId,
        navigate,
        onSuccess,
        setStatePatch,
        submittedSnapshot: currentSnapshot,
        t,
        validateStep1,
        validateStep2,
        vendorContext,
    });

    return (
        <>
            <form ref={formRef} onSubmit={handleSubmit} className="mx-auto max-w-4xl space-y-8">
                <KriFormStepIndicator currentStep={state.currentStep} isSubmitting={state.isSubmitting} onStepClick={(index) => setStatePatch({ currentStep: index, error: null })} />
                <Card className="flex min-h-[560px] flex-col">
                    {visibleError ? <KriFormErrorBanner error={visibleError} /> : null}
                    {vendorContext ? <KriVendorContextBanner vendorName={vendorContext.vendorName} /> : null}

                    <WizardStepFields currentStep={state.currentStep} disabled={state.isSubmitting} className="min-w-0 flex-1 space-y-8">
                        <KriFormStepContent
                            currentStep={state.currentStep}
                            filteredRisks={filteredRisks}
                            formData={state.formData}
                            isLoadingRisks={isLoadingRisks}
                            isLoadingVendors={lookups.isLoadingVendors}
                            isSelectedRiskLinkedToVendor={isSelectedRiskLinkedToVendor}
                            onClearSelectedRisk={() => state.setFormField('risk_id', undefined)}
                            fieldErrors={detailErrors}
                            onInputChange={handleInputChange}
                            onRiskSearchChange={(riskSearch) => setStatePatch({ riskSearch })}
                            onRiskSelect={(riskId) => state.setFormField('risk_id', riskId)}
                            onSelectedCategoryChange={(selectedCategory) => setStatePatch({ selectedCategory })}
                            onSelectedDeptIdChange={(selectedDeptId) => setStatePatch({ selectedDeptId })}
                            onSelectedProcessChange={(selectedProcess) => setStatePatch({ selectedProcess })}
                            onSelectedVendorIdsChange={handleSelectedVendorIdsChange}
                            onShowOnlyVendorLinkedRisksChange={(showOnlyVendorLinkedRisks) =>
                                setStatePatch({ showOnlyVendorLinkedRisks })
                            }
                            onVendorSearchChange={(vendorSearch) => setStatePatch({ vendorSearch })}
                            riskSearch={state.riskSearch}
                            selectedCategory={state.selectedCategory}
                            selectedDeptId={state.selectedDeptId}
                            selectedProcess={state.selectedProcess}
                            selectedRisk={selectedRisk}
                            selectedVendorIds={state.selectedVendorIds}
                            selectedVendorOptions={selectedVendorOptions}
                            showOnlyVendorLinkedRisks={state.showOnlyVendorLinkedRisks}
                            uniqueCategories={uniqueCategories}
                            uniqueDepartments={uniqueDepartments}
                            uniqueProcesses={uniqueProcesses}
                            users={lookups.users}
                            vendorContext={vendorContext}
                            vendorOptions={lookups.vendorOptions}
                            vendorSearch={state.vendorSearch}
                        />
                    </WizardStepFields>

                    <KriFormFooter
                        cancelLabel={cancelLabel}
                        currentStep={state.currentStep}
                        isEdit={isEdit}
                        isSubmitting={state.isSubmitting}
                        onCancel={cancelForm}
                        onBack={() => setStatePatch({ currentStep: 0, error: null })}
                        onNext={() => { if (validateStep1()) setStatePatch({ currentStep: 1, error: null }); }}
                    />
                </Card>
            </form>

            <KriCreateDialogs
                errorText={state.error ? translateUiMessage(t, state.error) : null}
                isMismatchDialogOpen={state.isMismatchDialogOpen}
                isProtectedVendor={Boolean(vendorContext?.protectedChangeRequiresApproval)}
                isSubmitting={state.isSubmitting}
                pendingGovernedCreate={state.pendingGovernedCreate}
                onCancelGoverned={() => setStatePatch({ error: null, pendingGovernedCreate: null })}
                onCancelMismatch={() => setStatePatch({ isMismatchDialogOpen: false })}
                onConfirmGoverned={(requestReason) => void finalizeCreate({ ...state.pendingGovernedCreate, requestReason })}
                onCreate={(options) => void beginCreate(options)}
            />
            {confirmationDialog}
        </>
    );
}
