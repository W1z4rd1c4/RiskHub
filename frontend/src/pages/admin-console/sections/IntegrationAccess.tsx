import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { getIntegrationRestrictionLabel } from '@/components/access/permissionPresentation';
import { ConfirmDialog } from '@/components/ConfirmDialog';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { InlineMessage } from '@/components/ui/inline-message';
import { RefreshButton } from '@/components/ui/RefreshButton';
import { ErrorState, LoadingState } from '@/components/ui/state';
import { useFormat, useTranslation, type SafeTFunction } from '@/i18n/hooks';
import { adminKeys } from '@/lib/queryKeys';
import { searchText } from '@/lib/searchText';
import { adminApi } from '@/services/adminApi';

const areas = ['accounts', 'activity', 'limits'] as const;
type Area = (typeof areas)[number];
type Change = { kind: 'limits'; revision: number; blocked: string[]; previous: string[] }
    | { kind: 'revoke'; connection: string; account: string };
const outcomes = new Set([
    'read', 'approved', 'cancelled', 'denied', 'replay', 'linked', 'renewed', 'revoked', 'applied', 'failed',
    'prepared', 'downloaded', 'reserved', 'presented', 'confirm', 'cancel', 'waiting', 'reviewed', 'running',
    'complete', 'blocked', 'stale', 'stopped', 'pending', 'escalated', 'rejected', 'expired',
]);

function useLabels() {
    const { t } = useTranslation('admin');
    return (key: string, values?: Record<string, string | number>) => t('integration.access.' + key, values);
}

function RestrictionEditor({ policy, onSave }: {
    policy: Awaited<ReturnType<typeof adminApi.getIntegrationLimits>>;
    onSave: (change: Change) => void;
}) {
    const text = useLabels();
    const [blocked, setBlocked] = useState(policy.blocked);
    const [search, setSearch] = useState('');
    const changed = blocked.length !== policy.blocked.length || blocked.some((id) => !policy.blocked.includes(id));
    const { t } = useTranslation(['admin', 'settings']);
    const options = useMemo(() => policy.choices.map((key) => {
        const label = getIntegrationRestrictionLabel(key, t);
        return { key, label, query: searchText(key + ' ' + label) };
    }), [policy.choices, t]);
    const filter = searchText(search);
    const choices = options.filter(({ query }) => query.includes(filter));
    return (
        <div className="space-y-3">
            <p className="text-sm">{text('notice')}</p>
            <label className="block space-y-1 text-sm font-medium">
                <span>{text('search')}</span>
                <Input type="search" value={search} onChange={(event) => setSearch(event.currentTarget.value)} />
            </label>
            <div className="grid max-h-72 gap-2 overflow-auto rounded-lg border p-3 lg:grid-cols-2">
                {choices.length === 0 && <p className="text-sm">{text('empty_filter')}</p>}
                {choices.map(({ key, label }) => (
                    <label className="flex items-start gap-2 break-words p-1 text-sm" key={key}>
                        <Checkbox checked={blocked.includes(key)} onCheckedChange={(checked) => {
                            setBlocked((current) => checked ? [...current, key] : current.filter((entry) => entry !== key));
                        }} />
                        <span className="min-w-0">{label}</span>
                    </label>
                ))}
            </div>
            <div className="flex flex-wrap items-center gap-3">
                <p className="text-sm" aria-live="polite">{text('selected', { count: blocked.length })}</p>
                <Button disabled={!changed} onClick={() => onSave({ kind: 'limits', revision: policy.revision, blocked, previous: policy.blocked })}>
                    {text('save')}
                </Button>
                <Button disabled={!changed} variant="secondary" onClick={() => setBlocked(policy.blocked)}>{text('reset')}</Button>
            </div>
        </div>
    );
}

function confirmation(change: Change, t: SafeTFunction): string {
    if (change.kind === 'revoke') return t('integration.access.confirm_revoke', { account: change.account });
    const parts = [t('integration.access.confirm_save', { count: change.blocked.length })];
    const added = change.blocked.filter((key) => !change.previous.includes(key));
    const removed = change.previous.filter((key) => !change.blocked.includes(key));
    for (const [heading, keys] of [['adding', added], ['removing', removed]] as const) {
        if (!keys.length) continue;
        const names = keys.map((key) => '• ' + getIntegrationRestrictionLabel(key, t));
        parts.push([t('integration.access.' + heading), ...names].join('\n'));
    }
    return parts.join('\n\n');
}

function clientLabel(surface: string | null, t: SafeTFunction) {
    const known = surface === 'chatgpt' || surface === 'codex' || surface === 'web' || surface === 'oauth';
    return t('integration.clients.' + (known ? surface : 'unknown'));
}

function Details({ area }: { area: Area }) {
    const text = useLabels();
    const { t } = useTranslation(['admin', 'settings']);
    const format = useFormat();
    const cache = useQueryClient();
    const [offset, setOffset] = useState(0);
    const [review, setReview] = useState<Change | null>(null);
    const list = useQuery({
        queryKey: adminKeys.integrationDetails(area, offset),
        queryFn: async ({ signal }) => {
            if (area === 'limits') return { area, policy: await adminApi.getIntegrationLimits(signal) } as const;
            if (area === 'activity') return { area, rows: await adminApi.getIntegrationActivity(offset, signal) } as const;
            return { area, rows: await adminApi.getLinkedAccounts(offset, signal) } as const;
        },
        gcTime: 0,
        staleTime: 0,
    });
    const mutation = useMutation({
        retry: false,
        mutationFn: async (change: Change) => {
            if (change.kind === 'limits') {
                await adminApi.setIntegrationLimits({ blocked: change.blocked, revision: change.revision });
            } else {
                await adminApi.revokeConnection(change.connection);
            }
        },
        onSettled: async () => {
            setReview(null);
            await cache.invalidateQueries({ queryKey: adminKeys.integration() });
        },
    });
    if (list.isPending) return <LoadingState label={text(area)} />;
    if (!list.data || list.isError) {
        return <ErrorState title={text('error')} onRetry={() => void list.refetch()} isRetrying={list.isFetching} />;
    }
    const data = list.data;
    const busy = mutation.isPending || list.isFetching;
    const confirm = text(review?.kind === 'limits' ? 'save' : 'revoke');
    return (
        <div className="space-y-3">
            <div className="flex items-center justify-between gap-3">
                <h4 className="font-semibold">{text(area)}</h4>
                <RefreshButton isFetching={busy} onRefresh={() => void list.refetch()} />
            </div>
            {mutation.isSuccess && <InlineMessage tone="success">{text('saved')}</InlineMessage>}
            {mutation.isError && <InlineMessage tone="danger">{text('update_error')}</InlineMessage>}
            {data.area === 'limits' ? (
                <RestrictionEditor key={data.policy.revision} policy={data.policy} onSave={setReview} />
            ) : (
                <>
                    {data.rows.length === 0 && <p className="text-sm">{text('empty')}</p>}
                    {data.area === 'accounts' ? data.rows.map((row) => (
                        <article key={row.connection} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border p-3 text-sm">
                            <div className="min-w-0 space-y-1 break-words">
                                <p className="font-semibold">{row.account} · {row.email}</p>
                                <p>{text(row.active ? 'active' : 'inactive')} · {text('linked', { when: format.dateTime(row.created_at) })}</p>
                                <p className="font-mono text-xs">{row.reference}</p>
                                {row.last_used && <p>{clientLabel(row.surface, t)} · {text('last_used', { when: format.dateTime(row.last_used) })}</p>}
                            </div>
                            {row.active && (
                                <Button variant="secondary" disabled={busy} onClick={() => setReview({
                                    kind: 'revoke', connection: row.connection, account: row.email + ' · ' + row.reference,
                                })}>{text('revoke')}</Button>
                            )}
                        </article>
                    )) : data.rows.map((row, index) => (
                        // A plan can emit several events with the same correlation and time.
                        <article key={row.correlation + '-' + (offset + index)} className="space-y-1 break-words rounded-lg border p-3 text-sm">
                            <p className="font-semibold">{row.actor || text('unknown')} · {clientLabel(row.surface, t)} {row.reference && '· ' + row.reference}</p>
                            <p>
                                {text(row.operation.startsWith('integration.') ? 'setup' : row.operation.startsWith('connection.') ? 'access' : 'request')}
                                {' · '}{text('result.' + (outcomes.has(row.outcome) ? row.outcome : 'other'))}
                                {' · '}{format.dateTime(row.occurred_at)}
                            </p>
                            <p className="font-mono text-xs text-muted-foreground">{row.correlation}</p>
                        </article>
                    ))}
                    <div className="flex flex-wrap gap-2">
                        <Button variant="secondary" disabled={busy || offset === 0} onClick={() => setOffset(offset - 50)}>{text('previous')}</Button>
                        <Button variant="secondary" disabled={busy || data.rows.length < 50} onClick={() => setOffset(offset + 50)}>{text('next')}</Button>
                    </div>
                </>
            )}
            {review && (
                <ConfirmDialog
                    isOpen
                    title={confirm}
                    confirmLabel={confirm}
                    message={confirmation(review, t)}
                    onClose={() => setReview(null)}
                    onConfirm={() => mutation.mutateAsync(review)}
                />
            )}
        </div>
    );
}

export function IntegrationAccess() {
    const text = useLabels();
    const [area, setArea] = useState<Area | null>(null);
    return (
        <section className="space-y-3 border-t pt-5" aria-labelledby="plugin-access-title">
            <h3 id="plugin-access-title" className="font-semibold">{text('title')}</h3>
            <p className="text-sm text-muted-foreground">{text('help')}</p>
            <div className="flex flex-wrap gap-2">
                {areas.map((item) => (
                    <Button key={item} variant={area === item ? 'accent' : 'secondary'}
                        aria-expanded={area === item} aria-controls="plugin-access-details"
                        onClick={() => setArea(area === item ? null : item)}>{text(item)}</Button>
                ))}
            </div>
            <div id="plugin-access-details">{area && <Details key={area} area={area} />}</div>
        </section>
    );
}
