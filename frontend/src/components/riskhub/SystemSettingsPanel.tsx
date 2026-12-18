import { useEffect, useRef, useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { Settings2, Save } from 'lucide-react';
import { riskHubApi } from '@/services/riskHubApi';
import { apiClient } from '@/services/apiClient';
import type { GlobalConfig } from '@/services/riskHubApi';
import { THRESHOLD_KEYS } from '@/hooks/useRiskHubConfig';
import { invalidateCommitteeQueries } from '@/lib/queryClient';
import { dashboardKeys, riskHubKeys } from '@/lib/queryKeys';
import { Button } from '@/components/ui/button';
import { Card, CardHeader } from '@/components/ui/card';
import { Field } from '@/components/ui/field';
import { InlineMessage } from '@/components/ui/inline-message';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { useFeedback } from '@/hooks/useFeedback';
import { translateUiMessage, useFormat, useTranslation } from '@/i18n/hooks';
import { riskHubCapabilityEnabled, useRiskHubCapabilities } from './useRiskHubCapabilities';
import { EmptyState, ErrorState, LoadingState } from '@/components/ui/state';

const CATEGORY_LABELS: Record<string, { labelKey: string; descriptionKey: string }> = {
    risk_thresholds: {
        labelKey: 'admin:system_settings.categories.risk_thresholds.label',
        descriptionKey: 'admin:system_settings.categories.risk_thresholds.description'
    },
    approvals: {
        labelKey: 'admin:system_settings.categories.approvals.label',
        descriptionKey: 'admin:system_settings.categories.approvals.description'
    },
    notifications: {
        labelKey: 'admin:system_settings.categories.notifications.label',
        descriptionKey: 'admin:system_settings.categories.notifications.description'
    },
};

interface ConfigInputProps {
    config: GlobalConfig;
    canUpdate: boolean;
    onSave: (key: string, value: string, onPersisted?: () => void) => Promise<GlobalConfig | undefined>;
}

/**
 * One editable setting (DS-04 rewrite): `Field` names the control after the
 * setting and describes it with the setting description and allowed range;
 * `Switch` for booleans, `Input` for numbers and text, a "Save {name}" `Button`,
 * a success toast (D9) and the server error as an `InlineMessage` (AX-05).
 */
function ConfigInput({ config, canUpdate, onSave }: ConfigInputProps) {
    const { t } = useTranslation(['admin', 'common']);
    const format = useFormat();
    const [value, setValue] = useState(config.value);
    const [syncedServerValue, setSyncedServerValue] = useState(config.value);
    const feedback = useFeedback();
    const [saving, setSaving] = useState(false);
    const [errorKey, setErrorKey] = useState<string | null>(null);
    const mountedRef = useRef(true);
    const latestConfigValueRef = useRef(config.value);
    const lastSavedValueRef = useRef<string | null>(null);

    useEffect(() => {
        mountedRef.current = true;
        return () => {
            mountedRef.current = false;
        };
    }, []);

    useEffect(() => {
        latestConfigValueRef.current = config.value;
    }, [config.value]);

    useEffect(() => {
        if (config.value === syncedServerValue) return;
        setSyncedServerValue(config.value);
        if (value === syncedServerValue || lastSavedValueRef.current === value) {
            setValue(config.value);
            setErrorKey(null);
            lastSavedValueRef.current = null;
        }
    }, [config.value, syncedServerValue, value]);

    const isReadOnly = !config.is_editable || !canUpdate;
    const isIntEmpty = config.value_type === 'int' && value === '';
    const hasChanged = value !== config.value;
    const hasRange = config.min_value !== null && config.max_value !== null;
    const help = config.description || hasRange ? (
        <>
            {config.description}
            {config.description && hasRange ? ' ' : null}
            {hasRange
                ? t('admin:system_settings.range', {
                    min: format.number(config.min_value),
                    max: format.number(config.max_value),
                })
                : null}
        </>
    ) : undefined;

    const handleValueChange = (nextValue: string) => {
        lastSavedValueRef.current = null;
        setValue(nextValue);
        setErrorKey(null);
    };

    const handleSave = async () => {
        if (!hasChanged || !canUpdate || saving || isIntEmpty) return;
        const submittedValue = value;
        setErrorKey(null);
        setSaving(true);
        try {
            const saved = await onSave(config.key, submittedValue, () => {
                // Mark only after updateConfig resolves and BEFORE invalidateQueries so
                // an in-flight background refetch + failed save never clobbers the draft.
                if (mountedRef.current) {
                    lastSavedValueRef.current = submittedValue;
                }
            });
            if (!mountedRef.current) return;
            // Resync directly from the saved GlobalConfig when the server normalizes
            // the submitted value back to the prior syncedServerValue (so config.value
            // does not change on refetch and the effect above does not run).
            if (typeof saved?.value === 'string' && lastSavedValueRef.current === submittedValue) {
                setValue(saved.value);
                setErrorKey(null);
                if (saved.value === latestConfigValueRef.current) {
                    setSyncedServerValue(saved.value);
                    lastSavedValueRef.current = null;
                } else {
                    lastSavedValueRef.current = saved.value;
                }
            }
            // D9 / GAP-B-10: the save outcome is a toast, not a 2 s inline flash.
            feedback.success({ title: t('common:success.saved'), description: config.display_name });
        } catch (err) {
            lastSavedValueRef.current = null;
            if (!mountedRef.current) return;
            setErrorKey(apiClient.toUiMessageKey(err));
        } finally {
            if (mountedRef.current) {
                setSaving(false);
            }
        }
    };

    const saveButton = hasChanged && canUpdate && config.is_editable ? (
        <Button
            variant="accent"
            size="compact"
            onClick={() => void handleSave()}
            disabled={isIntEmpty}
            isLoading={saving}
            aria-label={t('admin:system_settings.save_named', { name: config.display_name })}
        >
            {saving ? null : <Save aria-hidden="true" />}
            {t('common:actions.save')}
        </Button>
    ) : null;

    const errorMessage = errorKey ? (
        <InlineMessage tone="danger">{translateUiMessage(t, errorKey)}</InlineMessage>
    ) : null;

    if (config.value_type === 'bool') {
        const checked = value.toLowerCase() === 'true';
        return (
            <div className="space-y-2 py-3">
                <div className="flex flex-wrap items-center justify-between gap-3">
                    <Field layout="inline" label={config.display_name} help={help} className="min-w-0 flex-1">
                        {(field) => (
                            <Switch
                                {...field}
                                checked={checked}
                                onCheckedChange={(next) => handleValueChange(next ? 'true' : 'false')}
                                disabled={isReadOnly || saving}
                            />
                        )}
                    </Field>
                    {saveButton}
                </div>
                {errorMessage}
            </div>
        );
    }

    const trimmedIntValue = value.trim();
    const formattedIntValue = (() => {
        if (trimmedIntValue === '' || !/^-?\d+$/.test(trimmedIntValue)) return '';
        const parsed = Number(trimmedIntValue);
        return Number.isSafeInteger(parsed)
            ? format.number(parsed)
            : trimmedIntValue.replace(/^(-?)0+(?=\d)/, '$1');
    })();

    return (
        <div className="space-y-2 py-3">
            <Field label={config.display_name} help={help}>
                {(field) => (
                    <div className="flex flex-wrap items-center gap-3">
                        {config.value_type === 'int' ? (
                            <Input
                                {...field}
                                type="text"
                                size="compact"
                                inputMode="numeric"
                                // PG-38: group digits in the UI language ("10,000,000" en /
                                // "10 000 000" cs); the change handler strips every separator.
                                value={formattedIntValue}
                                onChange={(e) => {
                                    const digits = e.target.value.replace(/[^0-9]/g, '');
                                    handleValueChange(digits === '' ? '' : digits.replace(/^0+(?=\d)/, ''));
                                }}
                                className="w-32 text-right font-mono"
                                disabled={isReadOnly || saving}
                            />
                        ) : (
                            <Input
                                {...field}
                                type="text"
                                size="compact"
                                value={value}
                                onChange={(e) => handleValueChange(e.target.value)}
                                className="min-w-0 flex-1"
                                disabled={isReadOnly || saving}
                            />
                        )}
                        {saveButton}
                    </div>
                )}
            </Field>
            {errorMessage}
        </div>
    );
}

export function SystemSettingsPanel() {
    const { t } = useTranslation(['admin', 'common']);
    const queryClient = useQueryClient();
    const { data: riskHubCapabilities } = useRiskHubCapabilities();
    const canUpdateSettings = riskHubCapabilityEnabled(riskHubCapabilities?.system_settings, 'can_update');

    const { data: configs, isLoading, error, isFetching, refetch } = useQuery({
        queryKey: riskHubKeys.globalConfig(),
        queryFn: () => riskHubApi.getAllConfig(),
    });

    const updateMutation = useMutation({
        mutationFn: async ({
            key,
            value,
            onPersisted,
        }: {
            key: string;
            value: string;
            onPersisted?: () => void;
        }) => {
            const saved = await riskHubApi.updateConfig(key, value);
            onPersisted?.();
            return saved;
        },
        onSuccess: async (_result, { key }) => {
            const refreshes: Promise<unknown>[] = [queryClient.invalidateQueries({ queryKey: riskHubKeys.globalConfig() })];
            if ((Object.values(THRESHOLD_KEYS) as string[]).includes(key)) {
                refreshes.push(queryClient.invalidateQueries({ queryKey: riskHubKeys.thresholdsPublic() }));
                refreshes.push(queryClient.invalidateQueries({ queryKey: dashboardKeys.overviewRoot() }));
                refreshes.push(invalidateCommitteeQueries(queryClient));
            }
            await Promise.all(refreshes);
        },
    });

    const handleSave = async (
        key: string,
        value: string,
        onPersisted?: () => void,
    ): Promise<GlobalConfig | undefined> => updateMutation.mutateAsync({ key, value, onPersisted });

    // DS-17 / GAP-C-11: shared loading and error (with retry) states.
    if (isLoading) {
        return <LoadingState label={t('common:loading.settings')} />;
    }

    if (error && !configs) {
        return (
            <ErrorState
                message={t('admin:errors.failed_to_load_settings')}
                onRetry={() => void refetch()}
                isRetrying={isFetching}
            />
        );
    }

    const categories = Object.keys(configs || {});

    return (
        <div className="space-y-6">
            <CardHeader icon={Settings2} title={t('admin:system_settings.title')} />

            {error ? (
                <ErrorState variant="banner" onRetry={() => void refetch()} isRetrying={isFetching} />
            ) : null}

            {categories.length === 0 ? (
                <EmptyState title={t('admin:system_settings.empty')} testId="system-settings-empty" />
            ) : null}

            {categories.map((category) => {
                const categoryInfo = CATEGORY_LABELS[category];
                const categoryConfigs = configs?.[category] || [];

                return (
                    <Card as="section" key={category} tone="nested" padding="compact">
                        <CardHeader
                            titleAs="h3"
                            title={categoryInfo ? t(categoryInfo.labelKey) : category}
                            description={categoryInfo ? t(categoryInfo.descriptionKey) : undefined}
                        />

                        <div className="divide-y divide-border">
                            {categoryConfigs.map((config) => (
                                <ConfigInput
                                    key={config.key}
                                    canUpdate={canUpdateSettings}
                                    config={config}
                                    onSave={handleSave}
                                />
                            ))}
                        </div>
                    </Card>
                );
            })}
        </div>
    );
}
