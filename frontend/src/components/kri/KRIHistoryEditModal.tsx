import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { Edit3 } from 'lucide-react';
import { DialogBody, DialogFooter, DialogHeader, DialogShell } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { InlineMessage } from '@/components/ui/inline-message';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { kriApi } from '@/services/kriApi';
import { apiClient } from '@/services/apiClient';
import type { KRIHistoryEntry, KRIHistoryEdit } from '@/types/kri';
import { translateUiMessage, useFormat, useTranslation } from '@/i18n/hooks';
import { formatKriUnit } from '@/lib/kriUnits';
import { formatKriPeriodDate } from '@/lib/kriHistory';
import { useDirtyTaskGuard } from '@/hooks/useDirtyTaskGuard';

interface KRIHistoryEditModalProps {
    isOpen: boolean;
    onClose: () => void;
    kriId: number;
    entry: KRIHistoryEntry;
    onSuccess: () => void;
    onError?: () => void;
}

export function KRIHistoryEditModal({ isOpen, onClose, kriId, entry, onSuccess, onError }: KRIHistoryEditModalProps) {
    const { t } = useTranslation(['kris', 'common', 'errorKeys']);
    const format = useFormat();
    const [newValue, setNewValue] = useState(entry.value.toString());
    const [reason, setReason] = useState('');
    const [isSubmitting, setIsSubmitting] = useState(false);
    const [result, setResult] = useState<{ type: 'success' | 'approval'; messageKey: string } | null>(null);
    const [errorKey, setErrorKey] = useState<string | null>(null);
    // PG-22: the corrected value and reason are never discarded silently.
    const { acceptCurrentSnapshot, confirmationDialog, requestLocalLeave } = useDirtyTaskGuard({
        busy: isSubmitting,
        currentSnapshot: JSON.stringify([newValue, reason]),
        enabled: isOpen,
    });
    const titleId = useId();
    const descriptionId = useId();
    const formId = useId();
    const closeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

    const clearCloseTimer = useCallback(() => {
        if (closeTimerRef.current !== null) {
            clearTimeout(closeTimerRef.current);
            closeTimerRef.current = null;
        }
    }, []);

    useEffect(() => () => {
        clearCloseTimer();
    }, [clearCloseTimer]);

    const handleClose = useCallback(() => {
        const hadPendingAutoClose = closeTimerRef.current !== null;
        clearCloseTimer();
        if (hadPendingAutoClose) {
            onSuccess();
        }
        onClose();
    }, [clearCloseTimer, onClose, onSuccess]);

    const handleSubmit = async (e: React.FormEvent) => {
        e.preventDefault();
        if (isSubmitting || result !== null) {
            return;
        }
        const parsedValue = Number(newValue.trim());
        if (newValue.trim() === '' || !Number.isFinite(parsedValue)) {
            setErrorKey('errorKeys.validation');
            return;
        }
        setIsSubmitting(true);
        setErrorKey(null);
        setResult(null);

        try {
            const data: KRIHistoryEdit = {
                value: parsedValue,
                reason: reason.trim(),
            };
            const response = await kriApi.requestHistoryEdit(kriId, entry.id, data);
            acceptCurrentSnapshot();

            if ('approval_id' in response) {
                // 202 - Approval required
                setResult({ type: 'approval', messageKey: 'errorKeys:approval_submitted' });
            } else {
                // 200 - Immediate update
                setResult({ type: 'success', messageKey: 'correction.success' });
            }

            clearCloseTimer();
            closeTimerRef.current = setTimeout(() => {
                closeTimerRef.current = null;
                onSuccess();
                onClose();
            }, 1500);
        } catch (err: unknown) {
            setErrorKey(apiClient.toUiMessageKey(err));
            onError?.();
        } finally {
            setIsSubmitting(false);
        }
    };

    return (
        <DialogShell
            isOpen={isOpen}
            onClose={handleClose}
            titleId={titleId}
            descriptionIds={[descriptionId]}
            isBusy={isSubmitting}
            dirtyGuard={{ requestLocalLeave, confirmationDialog }}
            size="standard"
        >
            <DialogHeader
                title={t('history_edit.request_correction', { ns: 'kris' })}
                description={`${t('history_edit.period', { ns: 'kris' })}: ${formatKriPeriodDate(entry.period_end, format.locale)}`}
                descriptionId={descriptionId}
                icon={Edit3}
                tone="warning"
                closeLabel={t('common:actions.close')}
            />

            <DialogBody>
                <form id={formId} onSubmit={handleSubmit} className="space-y-6">
                    {/* CRO Approval Warning */}
                    <InlineMessage tone="warning" live="off" className="p-3 text-xs font-medium">
                        {t('correction.warning')}
                    </InlineMessage>
                    {result && (
                        <InlineMessage tone={result.type === 'success' ? 'success' : 'warning'}>
                            {t(result.messageKey)}
                        </InlineMessage>
                    )}

                    {errorKey && (
                        <InlineMessage tone="danger">
                            {translateUiMessage(t, errorKey)}
                        </InlineMessage>
                    )}

                    <div className="space-y-1.5">
                        <span className="block text-eyebrow">
                            {t('values.original_value', { ns: 'kris' })}
                        </span>
                        <div className="px-4 py-3 bg-tint/5 rounded-lg text-foreground font-mono">
                            {format.metric(entry.value)} {formatKriUnit(entry.unit, t, entry.value)}
                        </div>
                    </div>

                    <Field label={t('history_edit.corrected_value_required', { ns: 'kris' })}>
                        {(field) => (
                            <Input
                                {...field}
                                type="number"
                                step="any"
                                value={newValue}
                                onChange={(e) => {
                                    setNewValue(e.target.value);
                                    if (errorKey) setErrorKey(null);
                                }}
                                required
                            />
                        )}
                    </Field>

                    <Field label={t('history_edit.reason_required', { ns: 'kris' })}>
                        {(field) => (
                            <Textarea
                                {...field}
                                value={reason}
                                onChange={(e) => setReason(e.target.value)}
                                required
                                rows={3}
                                placeholder={t('form.placeholders.correction_reason')}
                            />
                        )}
                    </Field>
                </form>
            </DialogBody>

            <DialogFooter
                cancelLabel={t('actions.cancel', { ns: 'common' })}
                submitForm={formId}
                submitDisabled={!reason.trim() || result !== null}
                submitLabel={isSubmitting ? t('history_edit.submitting', { ns: 'kris' }) : t('correction.submit', { ns: 'kris' })}
            />
        </DialogShell>
    );
}
