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

async function protection() {
    return { 'X-CSRF-Token': await authApi.ensureCsrf() };
}

export const connectedApplicationsApi = {
    list: (signal?: AbortSignal) => apiClient.get(root, { schema: personal, signal }),
    async decide(requestId: string, approve: boolean) {
        const { redirect_to } = await apiClient.post(root + '/consent', { request_id: requestId, approve }, {
            headers: await protection(),
            schema: z.object({ redirect_to: z.string().url().startsWith('https://') }),
        });
        window.location.replace(redirect_to);
    },
    async disconnect(connection: string) {
        return apiClient.post(root + '/' + encodeURIComponent(connection) + '/disconnect', {}, {
            schema: voidSchema, headers: await protection(),
        });
    },
    async signOutEverywhere() {
        await authApi.logoutAll();
        window.location.replace('/login');
    },
};
