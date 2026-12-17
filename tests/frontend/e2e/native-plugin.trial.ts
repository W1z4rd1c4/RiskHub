/** Synthetic clients on a loopback Linux installation. This is never release evidence. */
import { createHash, randomBytes, sign } from 'node:crypto';
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { z } from 'zod';

import { latestBearer, nativeEnroll, nativeHandoffSchema, nativeLogin } from './setup/native_browser_helpers';

const origin = 'https://127.0.0.1:19455';
const callback = origin + '/_private-callback';
const resource = origin + '/mcp';
const client = 'isolated-trial';
const workspace = 'BrowserTrial';
const tokens = z.object({ access_token: z.string().min(1), refresh_token: z.string().min(1) });
type Tokens = z.infer<typeof tokens>;
const result = z.object({
    isError: z.boolean().optional(),
    structuredContent: z.record(z.string(), z.unknown()).optional(),
});
const proposal = z.object({
    plan_id: z.string().min(1),
    review_url: z.string().startsWith(origin + '/settings?tab=connections&review='),
    state: z.literal('waiting'),
    confirmation_required: z.boolean(),
});
const nonce = () => randomBytes(32).toString('base64url');
const digest = (data: string) => createHash('sha256').update(data).digest('hex');
const part = (data: object) => Buffer.from(JSON.stringify(data)).toString('base64url');

function fixture() {
    const root = process.env.RISKHUB_PLUGIN_TRIAL;
    const logs = process.env.RISKHUB_PLUGIN_LOGS;
    if (!root || !logs) throw new Error('Use the isolated native_plugin_trial.py runner');
    const read = (file: string): unknown => JSON.parse(readFileSync(join(root, file), 'utf8'));
    const settings = z.object({
        secret: z.string().min(32), interaction: z.string(), required: z.boolean(),
    }).parse(read('trial-client.json'));
    const sensitive = new Set([settings.secret, ...settings.interaction.split('\n').filter(line => !line.startsWith('-'))]);
    const protect = (value: string) => {
        sensitive.add(value);
        return value;
    };
    const handoff = (account: 'admin' | 'cro') =>
        protect(nativeHandoffSchema.parse(read('handoff/' + account + '.json')).credential);
    const verifyRedaction = () => {
        const files = readdirSync(logs).filter(file => /^(?:app|audit)\.json\.log(?:\.\d+)?$/.test(file));
        for (const required of ['app.json.log', 'audit.json.log']) {
            if (!files.includes(required)) throw new Error('Missing service log');
        }
        for (const path of [join(root, 'server.log'), join(root, 'prepare.log'), ...files.map(file => join(logs, file))]) {
            const text = readFileSync(path, 'utf8');
            if (['app.json.log', 'audit.json.log'].some(file => path === join(logs, file)) && !text.trim()) {
                throw new Error('Empty service log');
            }
            if ([...sensitive].some(value => value.length >= 8 && text.includes(value))) {
                // Never include a raw log line or credential in an error or diff.
                throw new Error('Temporary credential in service log');
            }
        }
    };
    return { ...settings, handoff, protect, verifyRedaction };
}

async function confirm(page: Page, name: string) {
    await page.getByRole('button', { name, exact: true }).click();
    const modal = page.locator('[role="dialog"], [role="alertdialog"], dialog[open]').last();
    await modal.getByRole('button', { name, exact: true }).click();
    await expect(modal).toBeHidden();
}

async function consent(page: Page, accept: boolean, protect: (value: string) => string) {
    const verifier = protect(nonce());
    const state = protect(nonce());
    const query = new URLSearchParams({
        response_type: 'code', redirect_uri: callback, resource, client_id: client,
        scope: 'riskhub.read riskhub.change offline_access', state,
        code_challenge: createHash('sha256').update(verifier).digest('base64url'),
        code_challenge_method: 'S256',
    });
    await page.goto('/api/oauth/authorize?' + query.toString());
    await expect(page.getByText('Connect to ' + workspace + '?', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: accept ? 'Connect account' : 'Cancel', exact: true }).click();
    await page.waitForURL((url) => url.origin + url.pathname === callback);
    const params = new URL(page.url()).searchParams;
    expect(params.get('state')).toBe(state);
    expect(params.get('iss')).toBe(origin);
    if (!accept) {
        expect(params.get('error')).toBe('access_denied');
        expect(params.has('code')).toBe(false);
        return;
    }
    return {
        grant_type: 'authorization_code', redirect_uri: callback, code_verifier: verifier,
        code: z.string().min(1).parse(params.get('code')),
    };
}

function syntheticClient(api: APIRequestContext, settings: ReturnType<typeof fixture>) {
    async function exchange(form: Record<string, string>, status = 200) {
        const credentials = settings.protect(Buffer.from(client + ':' + settings.secret).toString('base64'));
        if (form.code) settings.protect(form.code);
        const response = await api.post('/api/oauth/token', {
            headers: { authorization: 'Basic ' + credentials }, form: { resource, ...form }, maxRedirects: 0,
        });
        expect(response.status()).toBe(status);
        const body: unknown = await response.json();
        const parsed = tokens.safeParse(body);
        if (status !== 200) expect(parsed.success).toBe(false);
        if (parsed.success) {
            settings.protect(parsed.data.access_token);
            settings.protect(parsed.data.refresh_token);
        }
        return body;
    }
    async function call(
        grant: Tokens, name: string, args: object, surface: 'chatgpt' | 'codex' = 'chatgpt', status = 200,
    ): Promise<z.infer<typeof result>> {
        const data = JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name, arguments: args } });
        const now = Math.floor(Date.now() / 1000);
        const signed = part({ alg: 'EdDSA', typ: 'JWT' }) + '.' + part({
            iss: workspace, aud: resource, purpose: 'riskhub_interactive', client_id: client,
            surface, iat: now, exp: now + 45, interactive: true, announced: true, host_allowed: true,
            jti: nonce(), access_sha256: digest(grant.access_token), body_sha256: digest(data),
        });
        const signature = sign(null, Buffer.from(signed), settings.interaction).toString('base64url');
        const response = await api.post('http://127.0.0.1:18359/mcp', {
            data, maxRedirects: 0,
            headers: {
                authorization: 'Bearer ' + grant.access_token, 'x-riskhub-interaction': settings.protect(signed + '.' + signature),
                'content-type': 'application/json', accept: 'application/json, text/event-stream',
            },
        });
        expect(response.status()).toBe(status);
        if (status !== 200) return {};
        return z.object({ result }).parse(await response.json()).result;
    }
    return { exchange, call };
}

async function exerciseChanges(
    page: Page, bearer: () => string | null, grant: Tokens, { call }: ReturnType<typeof syntheticClient>,
) {
    const readBoth = async () => {
        const account: Record<string, unknown> = {};
        for (const [module, action, path] of [
            ['preferences', 'get_preferences', '/preferences'],
            ['notifications', 'get_notification_preferences', '/notifications/preferences'],
        ]) {
            const response = await page.request.get('/api/v1' + path, {
                headers: { authorization: z.string().parse(bearer()) }, maxRedirects: 0,
            });
            expect(response.status()).toBe(200);
            account[module] = await response.json();
            for (const surface of ['chatgpt', 'codex'] as const) {
                const value = await call(grant, 'riskhub_' + module, { action, parameters: {} }, surface);
                expect(value.structuredContent?.evidence).toEqual(account[module]);
            }
        }
        return z.object({
            preferences: z.object({ theme: z.string() }).passthrough(),
            notifications: z.object({ approval_pending: z.boolean() }).passthrough(),
        }).parse(account);
    };
    const plan = async (steps: object[]) => {
        const response = await call(grant, 'riskhub_plan_changes', { steps });
        return proposal.parse(response.structuredContent);
    };
    const execute = (item: z.infer<typeof proposal>) => call(grant, 'riskhub_execute_plan', { plan_id: item.plan_id });
    const before = await readBoth();
    const theme = before.preferences.theme === 'light' ? 'dark' : 'light';
    const notify = !before.notifications.approval_pending;
    const steps = [
        { operation: 'preferences.update_preferences', values: { theme } },
        { operation: 'notifications.put_notification_preferences', values: { approval_pending: notify } },
    ];
    const preview = await plan(steps);
    expect(preview.confirmation_required).toBe(true);
    expect((await execute(preview)).isError).toBe(true);
    expect(await readBoth()).toEqual(before);
    await page.goto(preview.review_url);
    await expect(page.getByRole('heading', { name: /Step 1 .*Change my preferences/ })).toBeVisible();
    await expect(page.getByRole('heading', { name: /Step 2 .*Change notification settings/ })).toBeVisible();
    await page.getByRole('button', { name: 'Cancel this plan' }).click();
    await expect(page.getByText(/Plan cancelled/)).toBeVisible();
    const cancelled = await execute(preview);
    expect(cancelled.isError || cancelled.structuredContent?.state === 'cancelled').toBe(true);
    expect(await readBoth()).toEqual(before);

    const change = await plan(steps);
    await page.goto(change.review_url);
    await page.getByRole('button', { name: 'Confirm these changes' }).click();
    await expect(page.getByText(/Review recorded/)).toBeVisible();
    const receipt = await execute(change);
    expect(receipt.structuredContent?.state).toBe('complete');
    expect((await execute(change)).structuredContent).toEqual(receipt.structuredContent);
    const after = await readBoth();
    expect(after.preferences.theme).toBe(theme);
    expect(after.notifications.approval_pending).toBe(notify);

    const edit = await plan([{ operation: 'preferences.update_preferences', values: { theme: before.preferences.theme } }]);
    expect(edit.confirmation_required).toBe(false);
    expect((await execute(edit)).isError).toBe(true);
    await page.goto(edit.review_url);
    await expect(page.getByText('Review proposed changes', { exact: true })).toBeVisible();
    // The title renders before the data. Scroll only after the actual preview is available.
    await expect(page.getByText(/This is a routine correction|Review recorded/)).toBeVisible();
    await page.getByRole('link', { name: /back to connected applications/i }).scrollIntoViewIfNeeded();
    await expect(page.getByText(/Review recorded/)).toBeVisible();
    expect((await execute(edit)).structuredContent?.state).toBe('complete');
    expect((await readBoth()).preferences.theme).toBe(before.preferences.theme);
}

test('link, compare, review, renew and revoke a personal connection', async ({ context, page, request }) => {
    const settings = fixture();
    const host = syntheticClient(request, settings);
    const bearer = latestBearer(page);
    page.on('request', request => {
        const authorization = request.headers().authorization;
        if (authorization) settings.protect(authorization.replace(/^Bearer /i, ''));
    });
    let external = 0;
    let lastRefresh = 0;
    page.on('response', (response) => {
        if (response.url() === origin + '/api/v1/auth/refresh') lastRefresh = Date.now();
    });
    await context.route('**/*', async (route) => {
        const url = new URL(route.request().url());
        if (url.origin !== origin) {
            external += 1;
            return route.abort();
        }
        if (url.origin + url.pathname === callback) {
            return route.fulfill({ contentType: 'text/plain', body: 'Loopback authorization callback' });
        }
        return route.continue();
    });

    const password = settings.protect(nonce() + 'bH27!');
    const codes = await nativeEnroll(page, settings.handoff('admin'), password, settings.required);
    codes.forEach(settings.protect);
    const login = () => nativeLogin(page, 'native-admin@example.com', password, codes.shift());
    await login();
    await page.goto('/admin?tab=integration');
    await expect(page.getByText(/Rehearsal only/)).toBeVisible();
    const discovery = '/.well-known/oauth-authorization-server';
    expect((await request.get(discovery)).status()).toBe(404);
    await confirm(page, 'Approve workspace');
    await expect(page.getByText(/Enabled · Ready/)).toBeVisible();
    expect(await (await request.get(discovery)).json()).toMatchObject({ issuer: origin });
    expect((await request.get('/mcp')).status()).toBe(404);

    await consent(page, false, settings.protect);
    const link = async () => {
        const fields = await consent(page, true, settings.protect);
        for (const cookie of await context.cookies(origin + '/api/v1/auth/refresh')) settings.protect(cookie.value);
        if (!fields) throw new Error('No authorization code');
        const grant = tokens.parse(await host.exchange(fields));
        return { fields, grant };
    };
    const first = await link();
    await host.exchange(first.fields, 400);
    await host.call(first.grant, 'riskhub_identity', {}, 'chatgpt', 401);
    const { grant } = await link();
    expect((await host.call(grant, 'riskhub_identity', {})).structuredContent?.profile).toBe('native');
    const invalid = await host.call(grant, 'riskhub_preferences', { action: 'get_preferences', parameters: { user_id: 9999 } });
    expect(invalid.isError).toBe(true);
    await exerciseChanges(page, bearer, grant, host);
    const webLimits = () => page.request.get('/api/v1/admin/ai-integration/limits', {
        headers: { authorization: z.string().parse(bearer()) }, maxRedirects: 0,
    });
    const readLimits = (subject: Tokens, surface: 'chatgpt' | 'codex') =>
        host.call(subject, 'riskhub_admin', { action: 'get_ai_limits', parameters: {} }, surface);
    const limits = z.object({ revision: z.number(), blocked: z.array(z.string()), choices: z.array(z.string()) });
    const initial = limits.parse(await (await webLimits()).json());
    for (const surface of ['chatgpt', 'codex'] as const) {
        expect((await readLimits(grant, surface)).structuredContent?.evidence).toEqual(initial);
    }
    const restrict = (subject: Tokens, revision: number, blocked: string[]) =>
        host.call(subject, 'riskhub_plan_changes', {
            steps: [{ operation: 'admin.restrict_ai_access', values: { revision, blocked } }],
        }, 'codex');
    const policy = proposal.parse((await restrict(grant, initial.revision, ['module:vendors'])).structuredContent);
    expect(policy.confirmation_required).toBe(true);
    const apply = () => host.call(grant, 'riskhub_execute_plan', { plan_id: policy.plan_id }, 'codex');
    expect((await apply()).isError).toBe(true);
    expect(await (await webLimits()).json()).toEqual(initial);
    await page.goto(policy.review_url);
    await expect(page.getByRole('heading', { name: /Restrict integration access/ })).toBeVisible();
    await expect(page.getByText('No additional plugin restrictions', { exact: true })).toBeVisible();
    await expect(page.getByText('Block module · Vendors', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Confirm these changes' }).click();
    await expect(page.getByText(/Review recorded/)).toBeVisible();
    expect((await apply()).structuredContent?.state).toBe('complete');
    const saved = limits.parse(await (await webLimits()).json());
    expect(saved).toEqual({ ...initial, blocked: ['module:vendors'], revision: initial.revision + 1 });
    expect((await restrict(grant, saved.revision, [])).structuredContent?.state).toBe('blocked');

    await page.goto('/settings?tab=connections');
    await page.getByTestId('logout-button').click();
    await page.waitForURL(/\/login/);
    const refresh = (item: Tokens) => ({ grant_type: 'refresh_token', refresh_token: item.refresh_token });
    const renewed = tokens.parse(await host.exchange(refresh(grant)));
    expect((await host.call(renewed, 'riskhub_identity', {}, 'codex')).structuredContent?.profile).toBe('native');

    await login();
    await page.goto('/settings?tab=connections');
    await confirm(page, 'Disconnect application');
    await host.call(renewed, 'riskhub_identity', {}, 'chatgpt', 401);
    await host.exchange(refresh(renewed), 400);
    await page.getByTestId('logout-button').click();
    await page.waitForURL(/\/login/);
    // Both accounts share one IP. Respect the web refresh quota of ten per minute.
    const remaining = lastRefresh + 61_000 - Date.now();
    if (remaining > 0) await delay(remaining);
    const businessPassword = settings.protect(nonce() + 'bH27!');
    const backup = await nativeEnroll(page, settings.handoff('cro'), businessPassword, settings.required);
    backup.forEach(settings.protect);
    await nativeLogin(page, 'native-cro@example.com', businessPassword, backup.shift());
    const business = await link();
    expect((await webLimits()).status()).toBe(403);
    for (const surface of ['chatgpt', 'codex'] as const) {
        expect((await readLimits(business.grant, surface)).isError).toBe(true);
        const vendors = await host.call(business.grant, 'riskhub_vendors', { action: 'list_vendors', parameters: {} }, surface);
        expect(vendors.isError).toBe(true);
        const risks = await host.call(business.grant, 'riskhub_risks', { action: 'list_risks', parameters: {} }, surface);
        expect(risks.structuredContent?.evidence).toBeDefined();
    }
    const forbidden = await restrict(business.grant, saved.revision, [...saved.blocked, 'module:risks']);
    expect(forbidden.structuredContent?.state).toBe('blocked');
    expect(external).toBe(0);
    settings.verifyRedaction();
});
