import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';

import { useApprovalQueued } from '@/hooks/useApprovalQueued';
import { useRiskThresholds } from '@/hooks/useRiskHubConfig';
import { useDirtyTaskGuard } from '@/hooks/useDirtyTaskGuard';
import { isApprovalCreatedResponse, parseUpdateResult } from '@/lib/approvalUi';
import { riskScoreVariantClass } from '@/lib/severity';
import { ApiClientError } from '@/services/apiClient';
import { riskApi } from '@/services/riskApi';
import { riskHubApi } from '@/services/riskHubApi';
import { logError } from '@/services/logger';
import type { UserLookupItem } from '@/services/lookupApi';
import type { Risk, RiskCreate, RiskUpdate } from '@/types/risk';
import { RiskStatus } from '@/types/risk';

import { resolveRiskTypeCode } from './riskTypeDefaults';

interface RiskTypeOption {
    code: string;
}

interface UseRiskFormWorkflowArgs {
    initialData?: Risk;
    isEdit: boolean;
    onSuccess?: (riskId: number, acceptNavigation?: () => void, savedRisk?: Risk) => void | Promise<void>;
    /**
     * Page shown after an approval-routed submit (D12 / PM-2): the risk for an
     * edit (default `/risks/:id`), the register for a create (default `/risks`).
     */
    approvalReturnTo?: string;
    riskTypes: RiskTypeOption[];
}

export function createRiskFormSnapshot(
    formData: Partial<Risk>,
    riskTypes: RiskTypeOption[],
): string {
    return JSON.stringify([
        formData.name ?? '',
        formData.process ?? '',
        formData.subprocess ?? '',
        resolveRiskTypeCode(formData.risk_type, riskTypes),
        formData.category ?? '',
        formData.description ?? '',
        formData.department_id ?? null,
        formData.owner_id ?? null,
        Boolean(formData.is_priority),
        formData.gross_probability ?? null,
        formData.gross_impact ?? null,
        formData.net_probability ?? null,
        formData.net_impact ?? null,
        formData.acceptance_approver ?? '',
        formData.acceptance_date ?? '',
        formData.acceptance_justification ?? '',
    ]);
}

export function createInitialRiskFormData(risk?: Risk): Partial<Risk> {
    return {
        name: '',
        process: '',
        subprocess: '',
        risk_type: risk?.risk_type,
        category: '',
        description: '',
        status: RiskStatus.ACTIVE,
        is_priority: false,
        gross_probability: 3,
        gross_impact: 3,
        net_probability: 2,
        net_impact: 2,
        kri_indicator: '',
        kri_threshold_green: '',
        kri_threshold_yellow: '',
        kri_threshold_red: '',
        acceptance_approver: null,
        acceptance_justification: null,
        acceptance_date: null,
        ...risk,
    };
}

export function getUniqueRiskOwnerRoles(users: UserLookupItem[]): string[] {
    return [...new Set(users.map((user) => user.role_name).filter((role): role is string => Boolean(role)))];
}

export function validateRiskIdentity(formData: Partial<Risk>): Record<string, string> {
    const errors: Record<string, string> = {};
    if (!formData.name?.trim()) errors.name = 'risks:form.errors.name_required';
    if (!formData.process?.trim()) errors.process = 'risks:form.errors.process_required';
    if (!formData.category?.trim()) errors.category = 'risks:form.errors.category_required';
    if (!formData.description?.trim()) errors.description = 'risks:form.errors.description_required';
    return errors;
}

export function validateRiskOwnership(formData: Partial<Risk>): Record<string, string> {
    const errors: Record<string, string> = {};
    if (!formData.department_id) errors.department_id = 'risks:form.errors.department_required';
    if (!formData.owner_id) errors.owner_id = 'risks:form.errors.owner_required';
    return errors;
}

export function useRiskScorePresentation() {
    const { thresholds } = useRiskThresholds();

    const getScoreTextColor = (score: number) => {
        return riskScoreVariantClass('text', score, thresholds);
    };

    const getSliderAccent = (score: number) => {
        return riskScoreVariantClass('slider', score, thresholds);
    };

    return { getScoreTextColor, getSliderAccent };
}

export function useRiskFormWorkflow({
    initialData,
    isEdit,
    onSuccess,
    approvalReturnTo,
    riskTypes,
}: UseRiskFormWorkflowArgs) {
    const navigate = useNavigate();
    const announceApprovalQueued = useApprovalQueued();
    const [currentStep, setCurrentStep] = useState(0);
    const [isSubmitting, setIsSubmitting] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
    // Bumped on every failed step check so the form can focus the first invalid field (§4.8).
    const [failedValidationCount, setFailedValidationCount] = useState(0);
    const [formData, setFormData] = useState<Partial<Risk>>(() => createInitialRiskFormData(initialData));
    const {
        acceptCurrentSnapshot,
        confirmationDialog,
        requestLocalLeave,
    } = useDirtyTaskGuard({
        busy: isSubmitting,
        currentSnapshot: createRiskFormSnapshot(formData, riskTypes),
    });

    useEffect(() => {
        setFormData(createInitialRiskFormData(initialData));
        setFieldErrors({});
        setError(null);
    }, [initialData]);

    useEffect(() => {
        const resolvedRiskType = resolveRiskTypeCode(formData.risk_type, riskTypes);
        if (formData.risk_type === resolvedRiskType) return;

        const normalizedSnapshot = createRiskFormSnapshot(
            { ...formData, risk_type: resolvedRiskType },
            riskTypes,
        );
        const normalizedInitialSnapshot = createRiskFormSnapshot(
            createInitialRiskFormData(initialData),
            riskTypes,
        );
        if (normalizedSnapshot === normalizedInitialSnapshot) {
            acceptCurrentSnapshot(normalizedSnapshot);
        }

        setFormData((prev) => {
            if (prev.risk_type === resolvedRiskType) return prev;
            return { ...prev, risk_type: resolvedRiskType };
        });
    }, [acceptCurrentSnapshot, formData, initialData, riskTypes]);

    const handleInputChange = (field: keyof Risk, value: unknown) => {
        setFormData((prev) => {
            const nextData = { ...prev, [field]: value };

            if (field === 'owner_id') nextData.owner = null;

            return nextData;
        });

        setFieldErrors((prev) => {
            const nextErrors = { ...prev };
            if (prev[field]) {
                nextErrors[field] = '';
            }
            if (field === 'owner_id' && prev.department_id) {
                nextErrors.department_id = '';
            }
            return nextErrors;
        });
    };

    const selectOwner = (owner: UserLookupItem) => {
        setFormData((prev) => ({
            ...prev,
            owner_id: owner.id,
            owner: { id: owner.id, name: owner.name, email: owner.email },
            department_id: owner.department_id || prev.department_id,
        }));
        setFieldErrors((prev) => ({ ...prev, owner_id: '', department_id: '' }));
    };

    const applyStepErrors = (errors: Record<string, string>): boolean => {
        setFieldErrors(errors);
        const isValid = Object.keys(errors).length === 0;
        if (!isValid) setFailedValidationCount((count) => count + 1);
        return isValid;
    };

    const validateStep1 = (): boolean => applyStepErrors(validateRiskIdentity(formData));

    const validateStep2 = (): boolean => applyStepErrors(validateRiskOwnership(formData));

    const submit = async () => {
        if (!validateStep1()) {
            setCurrentStep(0);
            return;
        }
        if (!validateStep2()) {
            setCurrentStep(1);
            return;
        }
        const submittedSnapshot = createRiskFormSnapshot(formData, riskTypes);

        try {
            setIsSubmitting(true);
            setError(null);

            let savedRisk: Risk | undefined;
            if (isEdit && initialData) {
                const result = await riskApi.updateRisk(initialData.id, formData as RiskUpdate);
                const parsed = parseUpdateResult(result);
                if (parsed.kind === 'approval') {
                    // D12 / PM-2: back to the risk with the pending notice + toast.
                    acceptCurrentSnapshot(submittedSnapshot);
                    setIsSubmitting(false);
                    announceApprovalQueued({
                        approvalId: parsed.approvalId,
                        to: approvalReturnTo ?? `/risks/${initialData.id}`,
                    });
                    return;
                }
                if (!isApprovalCreatedResponse(result)) {
                    savedRisk = result;
                }
            } else {
                const riskTypeOptions = await riskHubApi.getPublicRiskTypes().catch(() => riskTypes);
                const resolvedRiskType = resolveRiskTypeCode(formData.risk_type, riskTypeOptions);
                const createPayload = { ...formData, risk_type: resolvedRiskType } as RiskCreate;

                if (formData.risk_type !== resolvedRiskType) {
                    setFormData((prev) => ({ ...prev, risk_type: resolvedRiskType }));
                }

                const result = await riskApi.createRisk(createPayload);
                if (isApprovalCreatedResponse(result)) {
                    // D12 / PM-2: no risk exists yet, so return to the register.
                    acceptCurrentSnapshot(createRiskFormSnapshot(createPayload, riskTypeOptions));
                    setIsSubmitting(false);
                    announceApprovalQueued({ approvalId: result.approval_id, to: approvalReturnTo ?? '/risks' });
                    return;
                }
                const newRisk = result;
                const acceptedSnapshot = createRiskFormSnapshot(createPayload, riskTypeOptions);
                acceptCurrentSnapshot(acceptedSnapshot);
                if (onSuccess) {
                    await onSuccess(newRisk.id, () => acceptCurrentSnapshot(acceptedSnapshot), newRisk);
                } else {
                    void navigate(`/risks/${newRisk.id}`);
                }
                return;
            }

            acceptCurrentSnapshot(submittedSnapshot);
            if (onSuccess && initialData) {
                await onSuccess(initialData.id, () => acceptCurrentSnapshot(submittedSnapshot), savedRisk);
            } else {
                void navigate(`/risks/${initialData?.id}`);
            }
        } catch (err: unknown) {
            logError('Error saving risk:', err);
            setError(err instanceof ApiClientError ? err.messageKey : 'errorKeys.save_risk_failed');
        } finally {
            setIsSubmitting(false);
        }
    };

    const nextStep = (event?: React.MouseEvent) => {
        if (event) {
            event.preventDefault();
            event.stopPropagation();
        }
        if (currentStep === 0 && !validateStep1()) return;
        if (currentStep === 1 && !validateStep2()) return;
        setCurrentStep((prev) => Math.min(prev + 1, 2));
    };

    const prevStep = () => setCurrentStep((prev) => Math.max(prev - 1, 0));

    return {
        confirmationDialog,
        currentStep,
        error,
        failedValidationCount,
        fieldErrors,
        formData,
        isSubmitting,
        handleInputChange,
        selectOwner,
        nextStep,
        prevStep,
        requestLocalLeave,
        setCurrentStep,
        submit,
    };
}
