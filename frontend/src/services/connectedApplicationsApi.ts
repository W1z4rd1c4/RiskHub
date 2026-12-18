import { apiClient } from '@/services/apiClient';
import { voidSchema, z } from '@/services/api/schemas';
import { authApi } from '@/services/authApi';

const root = '/auth/connections';

const application = z.object({
    connection: z.string().uuid(),
    reference: z.string(),
    active: z.boolean(),
    created_at: z.string(),
    last_used: z.string().nullable(),
    surface: z.enum(['chatgpt', 'codex']).nullable(),
    permissions: z.array(z.string()),
    reauthenticate: z.boolean(),
});

const personal = z.object({
    available: z.boolean(),
    account: z.string(),
    pending: z.object({ request_id: z.string(), workspace: z.string() }).nullable(),
    connections: z.array(application),
});

const download = z.object({
    download_id: z.string().uuid(),
    account: z.string(),
    surface: z.enum(['chatgpt', 'codex']),
    filename: z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._-]{0,156}\.csv$/),
    proof: z.string().regex(/^[a-f0-9]{64}$/),
    expires_at: z.string().datetime({ offset: true }),
});

const downloadPath = (key: string) => root + '/downloads/' + z.string().uuid().parse(key);

const review = z.object({
    plan_id: z.string().uuid(),
    surface: z.enum(['chatgpt', 'codex']),
    account: z.string(),
    expires_at: z.string().datetime({ offset: true }),
    confirmation_required: z.boolean(),
    proof: z.string().regex(/^[a-f0-9]{64}$/),
    steps: z.array(z.object({
        operation: z.string(),
        target: z.string(),
        code: z.string().nullable(),
        changes: z.record(z.string(), z.object({ before: z.unknown(), after: z.unknown() })),
        outcome: z.string(),
        depends_on: z.array(z.number().int().positive()),
        effects: z.record(z.string(), z.number().int().nonnegative()),
        recipients: z.array(z.string()),
        routing: z.array(z.string()),
        requires_privileged_approval: z.boolean(),
        proposal: z.unknown(),
    })).min(1).max(25),
});

export type ChangeReview = z.infer<typeof review>;
export type ReviewChoice = 'presented' | 'confirm' | 'cancel';

const reviewPath = (plan: string) => root + '/plans/' + z.string().uuid().parse(plan);

async function protection(signal?: AbortSignal) {
    return { 'X-CSRF-Token': await authApi.ensureCsrf(signal) };
}

export const connectedApplicationsApi = {
    list: (signal?: AbortSignal) => apiClient.get(root, { schema: personal, signal }),
    async decide(requestId: string, approve: boolean) {
        const { redirect_to } = await apiClient.post(root + '/consent', { request_id: requestId, approve }, {
            resolveHeaders: protection,
            schema: z.object({ redirect_to: z.string().url().startsWith('https://') }),
        });
        window.location.replace(redirect_to);
    },
    async disconnect(connection: string) {
        return apiClient.post(root + '/' + encodeURIComponent(connection) + '/disconnect', {}, {
            schema: voidSchema, resolveHeaders: protection,
        });
    },
    async preview(plan: string, signal?: AbortSignal) {
        const data = await apiClient.get(reviewPath(plan), { schema: review, signal });
        if (data.plan_id !== plan) throw new Error('Review unavailable');
        return data;
    },
    async review(plan: string, decision: ReviewChoice, proof: string) {
        return apiClient.post(reviewPath(plan), { decision, proof }, {
            resolveHeaders: protection,
            schema: z.object({ state: z.enum(['reviewed', 'cancelled']) }),
        });
    },
    async inspectDownload(key: string, signal?: AbortSignal) {
        const data = await apiClient.get(downloadPath(key), { schema: download, signal });
        if (data.download_id !== key) throw new Error('Download unavailable');
        return data;
    },
    async collect(data: z.infer<typeof download>, signal: AbortSignal) {
        const { download_id: key, proof, filename } = download.parse(data);
        const { blob, headers } = await apiClient.postBlob(downloadPath(key), { proof }, {
            resolveHeaders: () => protection(signal), timeoutMs: null, signal,
        });
        if (signal.aborted || headers.get('Content-Type')?.split(';')[0] !== 'text/csv' ||
            headers.get('Content-Disposition') !== 'attachment; filename="' + filename + '"') {
            throw new Error('Download unavailable');
        }
        const url = URL.createObjectURL(blob);
        const anchor = document.createElement('a');
        try {
            anchor.href = url;
            anchor.download = filename;
            document.body.appendChild(anchor);
            anchor.click();
        } finally {
            anchor.remove();
            window.setTimeout(() => URL.revokeObjectURL(url), 1000);
        }
    },
    async signOutEverywhere() {
        await authApi.logoutAll();
        window.location.replace('/login');
    },
};
