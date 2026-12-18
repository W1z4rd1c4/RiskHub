import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { ConfirmDialog } from '@/components/ConfirmDialog';
import { getPermissionLabel } from '@/components/access/permissionPresentation';
import { Button } from '@/components/ui/button';
import { CardTitle } from '@/components/ui/card';
import { InlineMessage } from '@/components/ui/inline-message';
import { RefreshButton } from '@/components/ui/RefreshButton';
import { ErrorState, LoadingState } from '@/components/ui/state';
import { useFormat, useTranslation } from '@/i18n/hooks';
import { usersKeys } from '@/lib/queryKeys';
import { connectedApplicationsApi as applications } from '@/services/connectedApplicationsApi';

type Action = { kind: 'disconnect'; connection: string; label: string }
    | { kind: 'everywhere' }
    | { kind: 'consent'; approve: boolean; request: string };

export function ConnectedApplications({ account }: { account: number }) {
    const { t } = useTranslation('settings');
    const format = useFormat();
    const cache = useQueryClient();
    const queryKey = usersKeys.applications(account);
    const [review, setReview] = useState<Exclude<Action, { kind: 'consent' }> | null>(null);
    const listing = useQuery({
        queryKey,
        queryFn: ({ signal }) => applications.list(signal),
        gcTime: 0,
        staleTime: 0,
        refetchOnMount: 'always',
    });
    const mutation = useMutation({
        retry: false,
        mutationFn: async (action: Action) => {
            if (action.kind === 'consent') return applications.decide(action.request, action.approve);
            if (action.kind === 'everywhere') return applications.signOutEverywhere();
            await applications.disconnect(action.connection);
        },
        onSettled: async (_, error, action) => {
            setReview(null);
            if (!error && action.kind === 'disconnect') await cache.invalidateQueries({ queryKey });
        },
    });
    if (listing.isPending) return <LoadingState label={t('connections.loading')} />;
    if (!listing.data || listing.isError) {
        return <ErrorState title={t('connections.load_error')} onRetry={() => void listing.refetch()} isRetrying={listing.isFetching} />;
    }
    const { account: name, pending, connections, available } = listing.data;
    const busy = listing.isFetching || mutation.isPending;
    return (
        <section className="space-y-5" aria-labelledby="connections-title">
            <div className="flex flex-wrap items-center justify-between gap-3">
                <CardTitle id="connections-title" as="h2">{t('connections.title')}</CardTitle>
                <RefreshButton isFetching={busy} onRefresh={() => void listing.refetch()} />
            </div>
            <p className="text-sm text-muted-foreground">{t('connections.account', { name })}</p>
            {mutation.isError && <InlineMessage tone="danger">{t('connections.failure')}</InlineMessage>}
            {pending && (
                <section className="space-y-3 rounded-lg border p-4">
                    <h3 className="break-words font-semibold">{t('connections.link', { workspace: pending.workspace })}</h3>
                    <p className="text-sm">{t('connections.rights', { name })}</p>
                    <p className="text-sm">{t('connections.notice')}</p>
                    <div className="flex flex-wrap gap-3">
                        <Button variant="accent" disabled={busy} onClick={() => mutation.mutate({
                            kind: 'consent', approve: true, request: pending.request_id,
                        })}>{t('connections.allow')}</Button>
                        <Button variant="secondary" disabled={busy} onClick={() => mutation.mutate({
                            kind: 'consent', approve: false, request: pending.request_id,
                        })}>{t('connections.decline')}</Button>
                    </div>
                </section>
            )}
            {!available && <p className="text-sm">{t('connections.unavailable')}</p>}
            {available && !pending && connections.length === 0 && <p className="text-sm">{t('connections.empty')}</p>}
            {connections.map((item) => {
                const client = item.surface === 'codex' ? 'Codex' : item.surface === 'chatgpt' ? 'ChatGPT' : t('connections.private');
                const label = t('connections.linked', { client, when: format.dateTime(item.created_at) }) + ' · ' + item.reference;
                return (
                    <article key={item.connection} className="space-y-2 rounded-lg border p-4 text-sm">
                        <h3 className="font-semibold">{label}</h3>
                        <p>{item.active ? t('connections.active') : t('connections.inactive')}</p>
                        {item.reauthenticate && <InlineMessage tone="info">{t('connections.reauthenticate')}</InlineMessage>}
                        {item.last_used && <p>{t('connections.used', { when: format.dateTime(item.last_used) })}</p>}
                        {item.active && (
                            <>
                                <details>
                                    <summary className="cursor-pointer">{t('connections.permissions')}</summary>
                                    <ul className="mt-2 list-inside list-disc break-all">
                                        {item.permissions.map((permission) => <li key={permission}>{getPermissionLabel(permission, t)}</li>)}
                                    </ul>
                                </details>
                                <Button variant="secondary" disabled={busy}
                                    onClick={() => setReview({ kind: 'disconnect', connection: item.connection, label })}>
                                    {t('connections.disconnect')}
                                </Button>
                            </>
                        )}
                    </article>
                );
            })}
            <div className="space-y-3 border-t pt-4">
                <p className="text-sm text-muted-foreground">{t('connections.sign_out_help')}</p>
                <Button variant="destructive" disabled={busy} onClick={() => setReview({ kind: 'everywhere' })}>
                    {t('connections.everywhere')}
                </Button>
            </div>
            {review && <ConfirmDialog
                isOpen
                onClose={() => setReview(null)}
                title={review.kind === 'disconnect' ? t('connections.disconnect') : t('connections.everywhere')}
                message={review.kind === 'disconnect' ? t('connections.confirm', { label: review.label }) : t('connections.confirm_everywhere')}
                confirmLabel={review.kind === 'disconnect' ? t('connections.disconnect') : t('connections.everywhere')}
                onConfirm={() => mutation.mutateAsync(review)}
            />}
        </section>
    );
}
