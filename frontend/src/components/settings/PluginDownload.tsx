import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQuery } from '@tanstack/react-query';

import { Button } from '@/components/ui/button';
import { CardTitle } from '@/components/ui/card';
import { InlineMessage } from '@/components/ui/inline-message';
import { LoadingState } from '@/components/ui/state';
import { useFormat, useTranslation } from '@/i18n/hooks';
import { usersKeys } from '@/lib/queryKeys';
import { connectedApplicationsApi as applications } from '@/services/connectedApplicationsApi';

type Report = Awaited<ReturnType<typeof applications.inspectDownload>>;

function DownloadAction({ data }: { data: Report }) {
    const { t } = useTranslation('settings');
    const format = useFormat();
    const [expired, setExpired] = useState(() => Date.parse(data.expires_at) <= Date.now());
    useEffect(() => {
        const timeout = window.setTimeout(() => setExpired(true), Math.max(0, Date.parse(data.expires_at) - Date.now()));
        return () => window.clearTimeout(timeout);
    }, [data.expires_at]);
    const transfer = useRef<AbortController | null>(null);
    useEffect(() => () => transfer.current?.abort(), []);
    const download = useMutation({
        retry: false, gcTime: 0, networkMode: 'always',
        mutationFn: (signal: AbortSignal) => applications.collect(data, signal),
    });
    function collect() {
        if (transfer.current) return;
        if (Date.parse(data.expires_at) <= Date.now()) {
            setExpired(true);
            return;
        }
        transfer.current = new AbortController();
        download.mutate(transfer.current.signal);
    }
    if (download.isSuccess) return <InlineMessage tone="success">{t('download.done')}</InlineMessage>;
    if (download.isError || (expired && !download.isPending)) {
        return <InlineMessage tone="danger">{t('download.unavailable')}</InlineMessage>;
    }
    return <>
        <p>{t('download.who', {
            account: data.account, client: data.surface === 'chatgpt' ? 'ChatGPT' : 'Codex',
            expires: format.dateTime(data.expires_at),
        })}</p>
        <p className="break-all font-medium"><bdi>{data.filename}</bdi></p>
        <InlineMessage tone="info">{t('download.explain')}</InlineMessage>
        <div>
            <Button disabled={download.isPending || expired} aria-busy={download.isPending}
                onClick={collect}>{t('download.collect')}</Button>
        </div>
    </>;
}

export function PluginDownload({ account, reference }: { account: number; reference: string }) {
    const { t } = useTranslation('settings');
    const valid = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(reference);
    const query = useQuery({
        queryKey: usersKeys.download(account, valid ? reference : ''),
        queryFn: ({ signal }) => applications.inspectDownload(reference, signal),
        retry: false, gcTime: 0, staleTime: 0, enabled: valid,
        refetchOnWindowFocus: false, refetchOnReconnect: false,
    });
    return <section className="space-y-4 p-5" aria-labelledby="plugin-download-title">
        <CardTitle id="plugin-download-title">{t('download.title')}</CardTitle>
        {!valid || query.isError ? <InlineMessage tone="danger">{t('download.unavailable')}</InlineMessage>
            : query.isPending ? <LoadingState label={t('review.loading')} />
                : <DownloadAction key={account + reference} data={query.data} />}
        <Link replace className="inline-block text-sm underline" to="/settings?tab=connections">{t('review.back')}</Link>
    </section>;
}
