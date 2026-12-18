import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQuery } from '@tanstack/react-query';

import { getIntegrationRestrictionLabel, getPermissionLabel } from '@/components/access/permissionPresentation';
import { Button } from '@/components/ui/button';
import { CardTitle } from '@/components/ui/card';
import { InlineMessage } from '@/components/ui/inline-message';
import { LoadingState } from '@/components/ui/state';
import { useFormat, useTranslation, type SafeTFunction } from '@/i18n/hooks';
import { usersKeys } from '@/lib/queryKeys';
import { connectedApplicationsApi as applications, type ChangeReview, type ReviewChoice } from '@/services/connectedApplicationsApi';

type Step = ChangeReview['steps'][number];

function label(key: string, t: SafeTFunction) {
    const fallback = key.replaceAll(/[._]/g, ' ');
    if (!/^[a-z][a-z_.]*$/.test(key)) return fallback;
    return t('review.labels.' + key.replaceAll('.', '_'), { defaultValue: fallback });
}

function Value({ data, name }: { data: unknown; name?: string }) {
    const { t } = useTranslation(['settings', 'admin']);
    if (data == null || data === '') return <span className="text-muted-foreground">{t('review.empty')}</span>;
    if (typeof data === 'boolean') return <>{data ? t('review.yes') : t('review.no')}</>;
    if (name === 'blocked' && Array.isArray(data) && data.length === 0) {
        return <span className="text-muted-foreground">{t('review.no_limits')}</span>;
    }
    if (name === 'blocked' && typeof data === 'string') {
        return <bdi>{getIntegrationRestrictionLabel(data, t)}</bdi>;
    }
    if (name === 'delivery_status' && typeof data === 'string'
        && ['pending', 'sent', 'failed', 'expired', 'cancelled'].includes(data)) {
        return <bdi>{t('native_users.message_delivery.' + data, { ns: 'admin' })}</bdi>;
    }
    if ((name === 'permissions' || name === 'effective_permissions') && typeof data === 'string') {
        return <bdi>{getPermissionLabel(data, t)}</bdi>;
    }
    if (typeof data !== 'object') return <bdi className="whitespace-pre-wrap [overflow-wrap:anywhere]">{String(data)}</bdi>;
    return <ul className="list-inside list-disc space-y-1">
        {Object.entries(data as Record<string, unknown>).map(([field, value]) => <li key={field}>
            {!Array.isArray(data) && <strong>{label(field, t)} </strong>}
            <Value data={value} name={Array.isArray(data) || ['before', 'after'].includes(field) ? name : field} />
        </li>)}
    </ul>;
}

function ActionStep({ step, number }: { step: Step; number: number }) {
    const { t } = useTranslation('settings');
    return <li className="space-y-3 rounded-lg border p-4 text-sm">
        <h3 className="font-semibold">{t('review.step', { number })} · {label(step.operation, t)}</h3>
        {step.target !== step.operation && <p className="break-words text-base">
            <bdi>{[step.code, step.target].filter(Boolean).join(' · ')}</bdi>
        </p>}
        <p>{t('review.expected')} <strong>{label(step.outcome, t)}</strong></p>
        {step.requires_privileged_approval && <p>{t('review.privileged')}</p>}
        {step.depends_on.length > 0 && <p>{t('review.dependencies', { steps: step.depends_on.join(', ') })}</p>}
        {Object.entries(step.changes).map(([field, pair]) => <section key={field} className="space-y-2 border-t pt-2">
            <h4 className="font-medium">
                {label(field === 'value' && step.operation === 'riskhub.update_config' ? 'configuration_value' : field, t)}
            </h4>
            <dl className="grid gap-3 sm:grid-cols-2">
                <div className="min-w-0">
                    <dt className="text-muted-foreground">{t('review.before')}</dt>
                    <dd><Value data={pair.before} name={field} /></dd>
                </div>
                <div className="min-w-0 rounded bg-muted p-2">
                    <dt className="font-medium">{t('review.after')}</dt>
                    <dd><Value data={pair.after} name={field} /></dd>
                </div>
            </dl>
        </section>)}
        {step.proposal != null && <div><h4 className="font-medium">{t('review.proposal')}</h4><Value data={step.proposal} /></div>}
        <dl className="space-y-2 border-t pt-2">
            {Object.keys(step.effects).length > 0 && <div>
                <dt className="font-medium">{t('review.effects')}</dt>
                <dd><Value data={step.effects} /></dd>
            </div>}
            {step.recipients.length > 0 && <div>
                <dt className="font-medium">{t('review.recipients')}</dt>
                <dd><Value data={step.recipients} /></dd>
            </div>}
            {step.routing.length > 0 && <div>
                <dt className="font-medium">{t('review.routing')}</dt>
                <dd><Value data={step.routing.map(value => label(value, t))} /></dd>
            </div>}
        </dl>
    </li>;
}

function ReviewedPlan({ data }: { data: ChangeReview }) {
    const { t } = useTranslation('settings');
    const format = useFormat();
    const [expired, setExpired] = useState(false);
    const footer = useRef<HTMLDivElement>(null);
    const sent = useRef(false);
    const { mutate, isPending, isIdle, isError, data: saved } = useMutation({
        retry: false,
        gcTime: 0,
        networkMode: 'always',
        mutationFn: (decision: ReviewChoice) => applications.review(data.plan_id, decision, data.proof),
    });
    useEffect(() => {
        const timeout = window.setTimeout(() => setExpired(true), Math.max(0, Date.parse(data.expires_at) - Date.now()));
        return () => window.clearTimeout(timeout);
    }, [data.expires_at]);

    // Opening the URL or fetching the plan alone is never evidence of presentation.
    useEffect(() => {
        if (data.confirmation_required || expired || !isIdle || !footer.current || !window.IntersectionObserver) return;
        let visible = false;
        let frame = 0;
        const show = () => {
            window.cancelAnimationFrame(frame);
            frame = window.requestAnimationFrame(() => {
                if (!visible || document.visibilityState !== 'visible' || sent.current ||
                    Date.parse(data.expires_at) <= Date.now()) return;
                sent.current = true;
                mutate('presented');
            });
        };
        const observer = new IntersectionObserver(([entry]) => {
            visible = entry.isIntersecting;
            show();
        });
        observer.observe(footer.current);
        document.addEventListener('visibilitychange', show);
        return () => {
            window.cancelAnimationFrame(frame);
            document.removeEventListener('visibilitychange', show);
            observer.disconnect();
        };
    }, [data, expired, isIdle, mutate]);

    if (saved) return <InlineMessage tone="success">
        {saved.state === 'cancelled' ? t('review.cancelled') : t('review.reviewed')}
    </InlineMessage>;
    if (expired || isError) return <InlineMessage tone="danger">{t('review.unavailable')}</InlineMessage>;
    return <>
        <p>{t('review.who', {
            client: data.surface === 'chatgpt' ? 'ChatGPT' : 'Codex',
            account: data.account, expires: format.dateTime(data.expires_at),
        })}</p>
        <InlineMessage tone="info">{data.confirmation_required ? t('review.explain') : t('review.routine')}</InlineMessage>
        <ol className="space-y-4">{data.steps.map((step, index) =>
            <ActionStep step={step} key={step.operation + index} number={index + 1} />)}</ol>
        <div ref={footer} className="flex flex-wrap gap-3">
            <Button disabled={isPending} variant="secondary"
                onClick={() => { sent.current = true; mutate('cancel'); }}>{t('review.cancel')}</Button>
            {data.confirmation_required && <Button disabled={isPending}
                onClick={() => mutate('confirm')}>{t('review.confirm')}</Button>}
            {!data.confirmation_required && !window.IntersectionObserver && <Button disabled={isPending}
                onClick={() => mutate('presented')}>{t('review.seen')}</Button>}
        </div>
    </>;
}

export function PluginReview({ account, plan }: { account: number; plan: string }) {
    const { t } = useTranslation('settings');
    const valid = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(plan);
    const query = useQuery({
        queryKey: usersKeys.review(account, valid ? plan : ''),
        queryFn: ({ signal }) => applications.preview(plan, signal),
        retry: false, gcTime: 0, staleTime: 0,
        refetchOnWindowFocus: false, refetchOnReconnect: false, enabled: valid,
    });
    return <section className="space-y-4 p-5" aria-labelledby="plugin-review-title">
        <CardTitle id="plugin-review-title">{t('review.title')}</CardTitle>
        {!valid || query.isError ? <InlineMessage tone="danger">{t('review.unavailable')}</InlineMessage>
            : query.isPending ? <LoadingState label={t('review.loading')} />
                : <ReviewedPlan key={account + plan} data={query.data} />}
        <Link replace className="inline-block text-sm underline" to="/settings?tab=connections">{t('review.back')}</Link>
    </section>;
}
