import { governedReasonRequirement } from '@/lib/governedReasonRequirement';
import { reasonField } from '@/services/api/governedReason';
import { governedMutationSuccess, governedMutationRejection } from '@/lib/governedMutationOutcome';
import { useCallback, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import { Field } from '@/components/ui/field';
import { Input, type InputProps } from '@/components/ui/input';
import { SearchableEntitySelect } from '@/components/ui/SearchableEntitySelect';
import { Textarea } from '@/components/ui/textarea';
import { useAccountabilityReassignmentScenario } from '@/hooks/useAccountabilityReassignmentScenario';
import { useDebouncedValue } from '@/hooks/useDebouncedValue';
import { useDirtyTaskGuard } from '@/hooks/useDirtyTaskGuard';
import { useSubmitErrorFocus } from '@/hooks/useFocusFirstInvalidField';
import { useTranslation } from '@/i18n/hooks';
import { getRoleLabel } from '@/lib/roleLabels';
import { ictRegisterKeys } from '@/lib/queryKeys';
import { assetApi } from '@/services/assetApi';
import { lookupApi, type UserLookupItem } from '@/services/lookupApi';
import { logError } from '@/services/logger';
import type { Asset } from '@/types/asset';
import { type ProcessApprovalQueuedResponse } from '@/types/process';

import { FormActions, FormErrorSummary, FormLoadFailedNotice, FormSection } from '../shared/EntityFormChrome';
import { RegisterChoiceField } from '../shared/RegisterChoiceField';
import { ASSET_CONTROLLED_CODES, buildAssetWritePayload } from './assetsPagePresentation';

interface AssetFormProps {
    initialData?: Asset;
    isEdit?: boolean;
    onSaved: (asset: Asset) => void;
    onApprovalQueued?: (response: ProcessApprovalQueuedResponse) => void;
    onCancel?: () => void;
}

type FormFields = {
    name: string;
    asset_type: string;
    asset_level: string;
    description: string;
    physical_location: string;
    deployment_model: string;
    alternative_names: string;
    business_owner_user_id: string;
    owning_department_id: string;
    ict_owner_user_id: string;
    gdpr_relevance: string;
    ai_relevance: string;
    data_classification: string;
    confidentiality_rating: string;
    integrity_rating: string;
    availability_rating: string;
    authenticity_rating: string;
    impact_client: string;
    impact_regulatory: string;
    substitutability_rating: string;
    vendor_dependency_rating: string;
    internet_exposed: string;
    preliminary_criticality: string;
    lifecycle_state: string;
    standard_support_end_date: string;
    extended_support_end_date: string;
    custom_support_end_date: string;
    last_legacy_risk_assessment_date: string;
    review_state: string;
    notes: string;
    request_reason: string;
};

const RATING_FIELDS = [
    'confidentiality_rating',
    'integrity_rating',
    'availability_rating',
    'authenticity_rating',
] as const;

function toFieldValue(value: string | number | null | undefined): string {
    return value === null || value === undefined ? '' : String(value);
}

function initialFields(asset?: Asset): FormFields {
    return {
        name: toFieldValue(asset?.name),
        asset_type: toFieldValue(asset?.asset_type),
        asset_level: toFieldValue(asset?.asset_level),
        description: toFieldValue(asset?.description),
        physical_location: toFieldValue(asset?.physical_location),
        deployment_model: toFieldValue(asset?.deployment_model),
        alternative_names: toFieldValue(asset?.alternative_names),
        business_owner_user_id: toFieldValue(asset?.business_owner_user_id),
        owning_department_id: toFieldValue(asset?.owning_department_id),
        ict_owner_user_id: toFieldValue(asset?.ict_owner_user_id),
        gdpr_relevance: toFieldValue(asset?.gdpr_relevance),
        ai_relevance: toFieldValue(asset?.ai_relevance),
        data_classification: toFieldValue(asset?.data_classification),
        confidentiality_rating: toFieldValue(asset?.confidentiality_rating),
        integrity_rating: toFieldValue(asset?.integrity_rating),
        availability_rating: toFieldValue(asset?.availability_rating),
        authenticity_rating: toFieldValue(asset?.authenticity_rating),
        impact_client: toFieldValue(asset?.impact_client),
        impact_regulatory: toFieldValue(asset?.impact_regulatory),
        substitutability_rating: toFieldValue(asset?.substitutability_rating),
        vendor_dependency_rating: toFieldValue(asset?.vendor_dependency_rating),
        internet_exposed: toFieldValue(asset?.internet_exposed),
        preliminary_criticality: toFieldValue(asset?.preliminary_criticality),
        lifecycle_state: toFieldValue(asset?.lifecycle_state),
        standard_support_end_date: toFieldValue(asset?.standard_support_end_date),
        extended_support_end_date: toFieldValue(asset?.extended_support_end_date),
        custom_support_end_date: toFieldValue(asset?.custom_support_end_date),
        last_legacy_risk_assessment_date: toFieldValue(asset?.last_legacy_risk_assessment_date),
        review_state: toFieldValue(asset?.review_state),
        notes: toFieldValue(asset?.notes),
        request_reason: '',
    };
}

function toNullableInt(value: string): number | null {
    const trimmed = value.trim();
    if (trimmed === '') {
        return null;
    }
    const parsed = Number.parseInt(trimmed, 10);
    return Number.isFinite(parsed) ? parsed : null;
}

function buildAssetFormPayload(fields: FormFields) {
    return buildAssetWritePayload({
        name: fields.name,
        asset_type: fields.asset_type,
        asset_level: fields.asset_level,
        description: fields.description,
        physical_location: fields.physical_location,
        deployment_model: fields.deployment_model,
        alternative_names: fields.alternative_names,
        business_owner_user_id: Number(fields.business_owner_user_id),
        ict_owner_user_id: Number(fields.ict_owner_user_id),
        owning_department_id: Number(fields.owning_department_id),
        gdpr_relevance: fields.gdpr_relevance,
        ai_relevance: fields.ai_relevance,
        data_classification: fields.data_classification,
        confidentiality_rating: toNullableInt(fields.confidentiality_rating),
        integrity_rating: toNullableInt(fields.integrity_rating),
        availability_rating: toNullableInt(fields.availability_rating),
        authenticity_rating: toNullableInt(fields.authenticity_rating),
        impact_client: toNullableInt(fields.impact_client),
        impact_regulatory: toNullableInt(fields.impact_regulatory),
        substitutability_rating: toNullableInt(fields.substitutability_rating),
        vendor_dependency_rating: toNullableInt(fields.vendor_dependency_rating),
        internet_exposed: fields.internet_exposed,
        preliminary_criticality: fields.preliminary_criticality,
        lifecycle_state: fields.lifecycle_state,
        standard_support_end_date: fields.standard_support_end_date,
        extended_support_end_date: fields.extended_support_end_date,
        custom_support_end_date: fields.custom_support_end_date,
        last_legacy_risk_assessment_date: fields.last_legacy_risk_assessment_date,
        review_state: fields.review_state,
        notes: fields.notes,
        ...reasonField(fields.request_reason),
    });
}

export function AssetForm({ initialData, isEdit = false, onSaved, onApprovalQueued, onCancel }: AssetFormProps) {
    const { t } = useTranslation('assets');
    const [fields, setFields] = useState<FormFields>(() => initialFields(initialData));
    const [isSubmitting, setIsSubmitting] = useState(false);
    const { formRef, focusInvalidField } = useSubmitErrorFocus(isSubmitting);
    const [error, setError] = useState<string | null>(null);
    const [fieldErrors, setFieldErrors] = useState<Partial<Record<keyof FormFields, string>>>({});
    const [businessOwnerSearch, setBusinessOwnerSearch] = useState('');
    const [ictOwnerSearch, setIctOwnerSearch] = useState('');
    const [departmentSearch, setDepartmentSearch] = useState('');
    const {
        acceptCurrentSnapshot,
        confirmationDialog,
        requestLocalLeave,
    } = useDirtyTaskGuard({
        busy: isSubmitting,
        currentSnapshot: JSON.stringify(buildAssetFormPayload(fields)),
    });
    const accountabilityScenario = useAccountabilityReassignmentScenario();

    const accountabilityChanged = Boolean(
        isEdit
        && initialData
        && (
            fields.business_owner_user_id !== toFieldValue(initialData.business_owner_user_id)
            || fields.ict_owner_user_id !== toFieldValue(initialData.ict_owner_user_id)
            || fields.owning_department_id !== toFieldValue(initialData.owning_department_id)
        ),
    );
    const reasonRequirement = governedReasonRequirement(initialData);
    const accountabilityChangeRequiresApproval = accountabilityChanged && accountabilityScenario.isEnabled;
    const requestReasonRequired = accountabilityChangeRequiresApproval || (isEdit && reasonRequirement === 'required');
    const accountabilityScenarioUnavailable = (isEdit && reasonRequirement === 'unavailable')
        || (accountabilityChanged && (accountabilityScenario.isLoading || accountabilityScenario.isError));
    let submitLabel = t('actions.create');
    if (requestReasonRequired) {
        submitLabel = t('actions.submit_for_approval');
    } else if (isEdit) {
        submitLabel = t('actions.save');
    }

    // Required fields in DOM order — drives focus-first-invalid (N12).
    const requiredFields: Array<keyof FormFields> = [
        'name',
        'business_owner_user_id',
        'ict_owner_user_id',
        'owning_department_id',
        ...(requestReasonRequired ? ['request_reason' as const] : []),
    ];
    const fieldRefs = useRef<Partial<Record<keyof FormFields, HTMLElement | null>>>({});
    const registerFieldRef = (field: keyof FormFields) => (element: HTMLElement | null) => {
        fieldRefs.current[field] = element;
    };

    const closedListsQuery = useQuery({
        queryKey: ictRegisterKeys.closedLists(),
        queryFn: () => assetApi.getClosedLists(),
        staleTime: 5 * 60_000,
    });

    const debouncedBusinessOwnerSearch = useDebouncedValue(businessOwnerSearch, 250);
    const debouncedIctOwnerSearch = useDebouncedValue(ictOwnerSearch, 250);
    const debouncedDepartmentSearch = useDebouncedValue(departmentSearch, 250);

    const businessOwnerQuery = useQuery({
        queryKey: ictRegisterKeys.assetOwnerLookup('business_owner', debouncedBusinessOwnerSearch),
        queryFn: () => lookupApi.getAssetOwners({ q: debouncedBusinessOwnerSearch || undefined, limit: 50 }),
        staleTime: 5 * 60_000,
    });
    const ictOwnerQuery = useQuery({
        queryKey: ictRegisterKeys.assetOwnerLookup('ict_owner', debouncedIctOwnerSearch),
        queryFn: () => lookupApi.getAssetOwners({ q: debouncedIctOwnerSearch || undefined, limit: 50 }),
        staleTime: 5 * 60_000,
    });
    const departmentQuery = useQuery({
        queryKey: ictRegisterKeys.assetDepartmentLookup(debouncedDepartmentSearch),
        queryFn: () => lookupApi.getAssetDepartments({ q: debouncedDepartmentSearch || undefined, limit: 50 }),
        staleTime: 5 * 60_000,
    });

    const listOptions = useMemo(() => {
        const lists = closedListsQuery.data ?? {};
        const toOptions = (name: string) =>
            (lists[name] ?? []).map((value) => ({ value: String(value), label: String(value) }));
        return {
            ratingScale: toOptions('Skala15'),
        };
    }, [closedListsQuery.data]);

    const controlledOptions = useMemo(() => {
        const options = (field: keyof typeof ASSET_CONTROLLED_CODES) =>
            ASSET_CONTROLLED_CODES[field].map((value) => ({ value, label: t(`values.${field}.${value}`) }));
        return {
            assetTypes: options('asset_type'), assetLevels: options('asset_level'),
            deploymentModels: options('deployment_model'), yesNoUndetermined: options('gdpr_relevance'),
            dataClassifications: options('data_classification'), yesNo: options('internet_exposed'),
            criticalityClasses: options('preliminary_criticality'), lifecycleStates: options('lifecycle_state'),
            reviewStates: options('review_state'),
        };
    }, [t]);

    const ownerOptions = useCallback((data: UserLookupItem[] | undefined, currentId: number | null | undefined, currentOwner: Asset['business_owner']) => {
        const options = (data ?? []).map((user) => ({
            value: String(user.id),
            label: [`${user.name} — ${user.email}`, user.department_name ?? t('form.owner_no_department'), getRoleLabel(user.role_name, t) || t('form.owner_no_role')].join(' · '),
        }));
        if (currentId && currentOwner && !options.some((option) => option.value === String(currentId))) {
            options.push({ value: String(currentId), label: [currentOwner.name, currentOwner.department_name ?? t('form.owner_no_department'), getRoleLabel(currentOwner.role_name, t) || t('form.owner_no_role')].join(' · ') });
        }
        return options;
    }, [t]);
    const businessOwnerOptions = useMemo(() => ownerOptions(businessOwnerQuery.data, initialData?.business_owner_user_id, initialData?.business_owner), [businessOwnerQuery.data, initialData, ownerOptions]);
    const ictOwnerOptions = useMemo(() => ownerOptions(ictOwnerQuery.data, initialData?.ict_owner_user_id, initialData?.ict_owner), [ictOwnerQuery.data, initialData, ownerOptions]);
    const departmentOptions = useMemo(() => {
        const options = (departmentQuery.data ?? []).map((department) => ({ value: String(department.id), label: `${department.name} (${department.code})` }));
        if (initialData?.owning_department_id && initialData.owning_department && !options.some((option) => option.value === String(initialData.owning_department_id))) {
            options.push({ value: String(initialData.owning_department_id), label: `${initialData.owning_department.name} (${initialData.owning_department.code})` });
        }
        return options;
    }, [departmentQuery.data, initialData]);

    const setField = useCallback((field: keyof FormFields, value: string) => {
        setFields((current) => ({ ...current, [field]: value }));
        setFieldErrors((current) => {
            if (!current[field]) return current;
            const next = { ...current };
            delete next[field];
            return next;
        });
    }, []);

    const setBusinessOwner = (value: string) => {
        const selected = (businessOwnerQuery.data ?? []).find((owner) => String(owner.id) === value);
        const selectedDepartment = selected?.department_id?.toString() ?? '';
        setFields((current) => ({
            ...current,
            business_owner_user_id: value,
            owning_department_id: current.owning_department_id || selectedDepartment,
        }));
        setFieldErrors((current) => {
            const next = { ...current };
            delete next.business_owner_user_id;
            if (!fields.owning_department_id && selectedDepartment) {
                delete next.owning_department_id;
            }
            return next;
        });
    };

    const validate = (): Partial<Record<keyof FormFields, string>> => {
        const nextErrors: Partial<Record<keyof FormFields, string>> = {};
        if (!fields.name.trim()) {
            nextErrors.name = t('form.errors.name_required');
        }
        if (!fields.business_owner_user_id) nextErrors.business_owner_user_id = t('form.errors.business_owner_required');
        if (!fields.ict_owner_user_id) nextErrors.ict_owner_user_id = t('form.errors.ict_owner_required');
        if (!fields.owning_department_id) nextErrors.owning_department_id = t('form.errors.owning_department_required');
        if (requestReasonRequired && !fields.request_reason.trim()) {
            nextErrors.request_reason = t('form.errors.request_reason_required');
        }
        return nextErrors;
    };

    const handleSubmit = async (event: React.FormEvent) => {
        event.preventDefault();
        if (accountabilityScenarioUnavailable) return;
        const validationErrors = validate();
        setFieldErrors(validationErrors);
        const firstInvalid = requiredFields.find((field) => validationErrors[field]);
        if (firstInvalid) {
            fieldRefs.current[firstInvalid]?.focus();
            return;
        }

        const payload = buildAssetFormPayload(fields);

        try {
            setIsSubmitting(true);
            setError(null);
            const saved = isEdit && initialData
                ? await assetApi.updateAsset(initialData.id, payload)
                : await assetApi.createAsset(payload);
            const outcome = governedMutationSuccess(saved);
            acceptCurrentSnapshot();
            if (outcome.kind === 'pending') {
                onApprovalQueued?.(outcome.response);
            } else {
                onSaved(outcome.response);
            }
        } catch (submitError) {
            logError('Failed to save asset:', submitError);
            const rejection = governedMutationRejection(submitError);
            if (rejection.field === 'request_reason') {
                setError(null);
                setFieldErrors((current) => ({ ...current, request_reason: t('form.errors.request_reason_required') }));
                focusInvalidField();
            } else {
                setError(t(`form.errors.${rejection.message}`));
            }
        } finally {
            setIsSubmitting(false);
        }
    };

    const selectField = (
        field: keyof FormFields,
        label: string,
        options: Array<{ value: string; label: string }>,
        testId: string,
    ) => (
        <RegisterChoiceField
            key={field}
            field={field}
            label={label}
            value={fields[field]}
            error={fieldErrors[field]}
            options={options}
            emptyLabel={t('form.not_set')}
            testId={testId}
            onChange={setField}
        />
    );

    const textField = (
        field: keyof FormFields,
        label: string,
        testId: string,
        props: InputProps = {},
    ) => (
        <Field
            label={label}
            required={props.required}
            error={fieldErrors[field]}
        >
            {(control) => (
                <Input
                    {...control}
                    {...props}
                    ref={registerFieldRef(field)}
                    data-testid={testId}
                    value={fields[field]}
                    onChange={(event) => setField(field, event.target.value)}
                />
            )}
        </Field>
    );

    const hasFieldErrors = Object.keys(fieldErrors).length > 0;

    return (
        <form ref={formRef} noValidate onSubmit={(event) => void handleSubmit(event)} className="space-y-6">
            <fieldset disabled={isSubmitting} className="min-w-0 space-y-6 border-0 p-0">
            {error || hasFieldErrors ? (
                <FormErrorSummary message={error ?? t('form.errors.fix_fields')} />
            ) : null}

            {closedListsQuery.isError || businessOwnerQuery.isError || ictOwnerQuery.isError || departmentQuery.isError ? (
                <FormLoadFailedNotice
                    message={t('form.errors.lists_failed')}
                    retryLabel={t('actions.retry')}
                    onRetry={() => {
                        void closedListsQuery.refetch();
                        void businessOwnerQuery.refetch();
                        void ictOwnerQuery.refetch();
                        void departmentQuery.refetch();
                    }}
                />
            ) : null}

            <FormSection title={t('form.sections.identity')}>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
                    {textField('name', t('form.name'), 'asset-form-name', { required: true })}
                    {selectField('asset_type', t('form.asset_type'), controlledOptions.assetTypes, 'asset-form-asset-type')}
                    {selectField('asset_level', t('form.asset_level'), controlledOptions.assetLevels, 'asset-form-asset-level')}
                    {selectField('deployment_model', t('form.deployment_model'), controlledOptions.deploymentModels, 'asset-form-deployment-model')}
                    {textField('physical_location', t('form.physical_location'), 'asset-form-physical-location')}
                    {textField('alternative_names', t('form.alternative_names'), 'asset-form-alternative-names')}
                </div>
                <Field label={t('form.description')}>
                    {(control) => (
                        <Textarea
                            {...control}
                            data-testid="asset-form-description"
                            value={fields.description}
                            onChange={(event) => setField('description', event.target.value)}
                            rows={2}
                        />
                    )}
                </Field>
            </FormSection>

            <FormSection title={t('form.sections.ownership')}>
                <div className="grid grid-cols-1 gap-5 md:grid-cols-2 xl:grid-cols-3">
                    <Field label={t('form.business_owner')} required error={fieldErrors.business_owner_user_id}>
                        {(control) => <SearchableEntitySelect {...control} value={fields.business_owner_user_id} onValueChange={setBusinessOwner} options={businessOwnerOptions} searchValue={businessOwnerSearch} onSearchChange={setBusinessOwnerSearch} placeholder={t('form.business_owner_placeholder')} searchPlaceholder={t('form.owner_search')} triggerTestId="asset-form-business-owner" triggerRef={registerFieldRef('business_owner_user_id')} />}
                    </Field>
                    <Field label={t('form.ict_owner')} required error={fieldErrors.ict_owner_user_id}>
                        {(control) => <SearchableEntitySelect {...control} value={fields.ict_owner_user_id} onValueChange={(value) => setField('ict_owner_user_id', value)} options={ictOwnerOptions} searchValue={ictOwnerSearch} onSearchChange={setIctOwnerSearch} placeholder={t('form.ict_owner_placeholder')} searchPlaceholder={t('form.owner_search')} triggerTestId="asset-form-ict-owner" triggerRef={registerFieldRef('ict_owner_user_id')} />}
                    </Field>
                    <Field label={t('form.owner_department')} required error={fieldErrors.owning_department_id}>
                        {(control) => <SearchableEntitySelect {...control} value={fields.owning_department_id} onValueChange={(value) => setField('owning_department_id', value)} options={departmentOptions} searchValue={departmentSearch} onSearchChange={setDepartmentSearch} placeholder={t('form.department_placeholder')} searchPlaceholder={t('form.department_search')} triggerTestId="asset-form-owner-department" triggerRef={registerFieldRef('owning_department_id')} />}
                    </Field>
                    {selectField('gdpr_relevance', t('form.gdpr_relevance'), controlledOptions.yesNoUndetermined, 'asset-form-gdpr-relevance')}
                    {selectField('ai_relevance', t('form.ai_relevance'), controlledOptions.yesNoUndetermined, 'asset-form-ai-relevance')}
                    {selectField('data_classification', t('form.data_classification'), controlledOptions.dataClassifications, 'asset-form-data-classification')}
                </div>
            </FormSection>

            <FormSection title={t('form.sections.ratings')}>
                <div className="grid grid-cols-2 md:grid-cols-4 gap-5">
                    {RATING_FIELDS.map((field) => (
                        <div key={field} className="contents">
                            {selectField(field, t(`form.${field}`), listOptions.ratingScale, `asset-form-${field.replaceAll('_', '-')}`)}
                        </div>
                    ))}
                </div>
                <p className="text-xs text-muted-foreground">{t('form.ratings_note')}</p>
            </FormSection>

            <FormSection title={t('form.sections.impact_dependencies')}>
                <div className="grid grid-cols-2 md:grid-cols-3 gap-5">
                    {selectField('impact_client', t('form.impact_client'), listOptions.ratingScale, 'asset-form-impact-client')}
                    {selectField('impact_regulatory', t('form.impact_regulatory'), listOptions.ratingScale, 'asset-form-impact-regulatory')}
                    {selectField('substitutability_rating', t('form.substitutability_rating'), listOptions.ratingScale, 'asset-form-substitutability-rating')}
                    {selectField('vendor_dependency_rating', t('form.vendor_dependency_rating'), listOptions.ratingScale, 'asset-form-vendor-dependency-rating')}
                    {selectField('internet_exposed', t('form.internet_exposed'), controlledOptions.yesNo, 'asset-form-internet-exposed')}
                    {selectField('preliminary_criticality', t('form.preliminary_criticality'), controlledOptions.criticalityClasses, 'asset-form-preliminary-criticality')}
                </div>
            </FormSection>

            <FormSection title={t('form.sections.lifecycle')}>
                <div className="grid grid-cols-2 md:grid-cols-3 gap-5">
                    {selectField('lifecycle_state', t('form.lifecycle_state'), controlledOptions.lifecycleStates, 'asset-form-lifecycle-state')}
                    {textField('standard_support_end_date', t('form.standard_support_end_date'), 'asset-form-standard-support-end-date', { type: 'date' })}
                    {textField('extended_support_end_date', t('form.extended_support_end_date'), 'asset-form-extended-support-end-date', { type: 'date' })}
                    {textField('custom_support_end_date', t('form.custom_support_end_date'), 'asset-form-custom-support-end-date', { type: 'date' })}
                    {textField('last_legacy_risk_assessment_date', t('form.last_legacy_risk_assessment_date'), 'asset-form-last-legacy-risk-assessment-date', { type: 'date' })}
                    {selectField('review_state', t('form.review_state'), controlledOptions.reviewStates, 'asset-form-review-state')}
                </div>
                <Field label={t('form.notes')}>
                    {(control) => (
                        <Textarea
                            {...control}
                            data-testid="asset-form-notes"
                            value={fields.notes}
                            onChange={(event) => setField('notes', event.target.value)}
                            rows={3}
                        />
                    )}
                </Field>
                <Field
                    label={t('form.request_reason')}
                    required={requestReasonRequired}
                    error={fieldErrors.request_reason}
                    help={t('form.request_reason_help')}
                >
                    {(control) => (
                        <Textarea
                            {...control}
                            ref={registerFieldRef('request_reason')}
                            data-testid="asset-form-request-reason"
                            value={fields.request_reason}
                            onChange={(event) => setField('request_reason', event.target.value)}
                            rows={3}
                        />
                    )}
                </Field>
            </FormSection>

            {isEdit && reasonRequirement === 'unavailable' ? <FormErrorSummary message={t('common:governed_mutation.capability_unavailable')} /> : null}
            <FormActions
                submitLabel={submitLabel}
                submitTestId="asset-form-submit"
                isSubmitting={isSubmitting}
                submitDisabled={accountabilityScenarioUnavailable}
                onCancel={onCancel ? () => requestLocalLeave(onCancel) : undefined}
                cancelLabel={t('actions.cancel')}
            />
            </fieldset>
            {confirmationDialog}
        </form>
    );
}
