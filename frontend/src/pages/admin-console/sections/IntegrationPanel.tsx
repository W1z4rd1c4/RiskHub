import { useState } from 'react';
import { IntegrationAccess } from './IntegrationAccess';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { ConfirmDialog } from '@/components/ConfirmDialog';
import { Button } from '@/components/ui/button';
import { CardTitle } from '@/components/ui/card';
import { InlineMessage } from '@/components/ui/inline-message';
import { RefreshButton } from '@/components/ui/RefreshButton';
import { ErrorState, LoadingState } from '@/components/ui/state';
import { useTranslation } from '@/i18n/hooks';
import { adminKeys } from '@/lib/queryKeys';
import { adminApi } from '@/services/adminApi';

type Change = Parameters<typeof adminApi.configureIntegration>[0];

export function IntegrationPanel() {
    const { t } = useTranslation('admin');
    const queryClient = useQueryClient();
    const [pending, setPending] = useState<{ change: Change; workspace: string | null } | null>(null);
    const queryKey = adminKeys.integration();
    const setup = useQuery({
        queryKey,
        queryFn: ({ signal }) => adminApi.getIntegration({ signal }),
    });
    const mutation = useMutation({
        mutationFn: adminApi.configureIntegration,
        onMutate: () => queryClient.cancelQueries({ queryKey }),
        onSuccess: (next) => {
            queryClient.setQueryData(queryKey, next);
            void queryClient.invalidateQueries({ queryKey, predicate: (entry) => entry.queryKey.length > 1 });
        },
        onError: () => { void queryClient.invalidateQueries({ queryKey }); },
        onSettled: () => setPending(null),
    });
    if (setup.isPending) {
        return <LoadingState label={t('console.loading')} />;
    }
    const data = setup.data;
    if (!data || setup.isError) {
        return <ErrorState title={t('integration.load_error')} onRetry={() => void setup.refetch()} isRetrying={setup.isFetching} />;
    }

    const busy = setup.isFetching || mutation.isPending;
    function open(action: Change['action']) {
        if (!data) return;
        mutation.reset();
        setPending({
            workspace: data.workspace,
            change: {
                action,
                revision: data.revision,
                ...(action === 'approve' ? { candidate: data.candidate } : {}),
            },
        });
    }

    return (
        <section className="space-y-5" aria-labelledby="integration-title">
            <div className="flex flex-wrap items-center justify-between gap-3">
                <CardTitle as="h2" id="integration-title">{t('integration.title')}</CardTitle>
                <RefreshButton isFetching={busy} onRefresh={() => void setup.refetch()} />
            </div>
            <div aria-live="polite" className="space-y-2">
                <p className="font-semibold">{t('integration.status.' + data.state)}</p>
                <p className="text-sm text-muted-foreground">
                    {data.enabled ? t('integration.reason.' + data.reason) : t('integration.off')}
                </p>
                {data.rehearsal && <InlineMessage tone="warning">{t('integration.rehearsal')}</InlineMessage>}
                {mutation.isError && <InlineMessage tone="danger">{t('integration.change_error')}</InlineMessage>}
            </div>
            <p className="text-sm">{t('integration.disclosure')}</p>
            <p className="text-sm text-muted-foreground">{t('integration.package', { version: data.version })}</p>
            {data.workspace && (
                <div className="space-y-3">
                    <p className="break-all font-medium">{t('integration.workspace', { workspace: data.workspace })}</p>
                    <div className="grid gap-4 lg:grid-cols-2">
                        {Object.entries(data.checks).map(([client, checks]) => (
                            <section className="rounded-lg border p-4" key={client}>
                                <h3 className="mb-3 font-semibold">{t('integration.clients.' + client)}</h3>
                                <dl className="space-y-2 text-sm">
                                    {Object.entries(checks).map(([stage, result]) => (
                                        <div key={stage} className="flex flex-wrap justify-between gap-2">
                                            <dt>{t('integration.stages.' + stage)}</dt>
                                            <dd className="font-medium">{t('integration.checks.' + result)}</dd>
                                        </div>
                                    ))}
                                </dl>
                            </section>
                        ))}
                    </div>
                </div>
            )}
            <div className="flex flex-wrap gap-3">
                {data.can_approve && (
                    <Button disabled={busy} onClick={() => open('approve')}>{t('integration.actions.approve')}</Button>
                )}
                <Button
                    variant={data.enabled ? 'destructive' : 'accent'}
                    disabled={busy}
                    onClick={() => open(data.enabled ? 'disable' : 'enable')}
                >
                    {data.enabled ? t('integration.actions.disable') : t('integration.actions.enable')}
                </Button>
            </div>
            <IntegrationAccess />
            {pending && (
                <ConfirmDialog
                    isOpen
                    title={t('integration.actions.' + pending.change.action)}
                    message={t('integration.confirm.' + pending.change.action, { workspace: pending.workspace })}
                    confirmLabel={t('integration.actions.' + pending.change.action)}
                    onClose={() => setPending(null)}
                    onConfirm={() => mutation.mutateAsync(pending.change)}
                />
            )}
        </section>
    );
}
