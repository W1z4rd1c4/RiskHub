import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import type { ChildProcess } from 'node:child_process';
import { test, expect, type Page } from '@playwright/test';
import {
    NativeEgressLog,
    latestBearer,
    nativeAuthConfigSchema,
    nativeEnroll,
    nativeHandoffSchema,
    nativeLogin,
    nativeTotp,
    startNativeBackend,
    stopNativeBackend,
    throttleNativeLogin,
    writeNativeEgressEvidence,
} from './setup/native_browser_helpers';

// An operator changes LOCAL_MFA_POLICY and restarts the API (#208,
// docs/security/identity-local-credentials.md#session-lifetime-and-revocation).
// optional -> required rejects existing password-only sessions and sends the
// account through factor enrollment at its next login; required -> optional keeps
// enforcing the confirmed factor. This spec owns the API process on the port the
// Vite server proxies to (NATIVE_E2E_SERVE_PORT).
test.use({ trace: 'off', screenshot: 'off', video: 'off' });
const root = process.env.NATIVE_E2E_ROOT;
const python = process.env.NATIVE_E2E_PYTHON;
const port = process.env.NATIVE_E2E_SERVE_PORT;
test.skip(!root || !python || !port, 'Requires a fresh native fixture whose API this spec may start and restart');

const email = 'native-admin@example.com';
const password = 'Policy transition passphrase 52!';
const egress = new NativeEgressLog('native-policy-transition');
let server: ChildProcess | null = null;
let initialPolicy: 'required' | 'optional' = 'required';
let completed = false;

async function restartWith(policy: 'required' | 'optional') {
    if (server) await stopNativeBackend(server);
    server = await startNativeBackend(python!, root!, port!, policy);
}
async function signIn(page: Page, code?: string) {
    await throttleNativeLogin();
    await page.getByLabel(/^email/i).fill(email);
    await page.getByLabel(/^password/i).fill(password);
    await page.getByRole('button', { name: /^sign in$/i }).click();
    if (code) {
        await page.getByLabel(/verification method/i).selectOption('recovery_code');
        await page.getByLabel(/^backup code/i).fill(code);
        await page.getByRole('button', { name: /^verify$/i }).click();
    }
}

test.beforeAll(async () => {
    server = await startNativeBackend(python!, root!, port!);
});
test.afterAll(async () => {
    if (server) await stopNativeBackend(server);
    writeNativeEgressEvidence(egress, initialPolicy, completed);
});

test('changing LOCAL_MFA_POLICY applies to existing sessions and the next login', async ({ browser, request }) => {
    test.setTimeout(180_000);
    initialPolicy = nativeAuthConfigSchema.parse(await (await request.get('/api/v1/auth/config')).json()).local_mfa_policy ?? 'required';
    const context = egress.track(await browser.newContext({ baseURL: process.env.FRONTEND_URL }));
    const page = await context.newPage();
    const bearer = latestBearer(page);
    const handoff = nativeHandoffSchema.parse(JSON.parse(readFileSync(resolve(root!, 'handoff/admin.json'), 'utf8')));
    const codes = await nativeEnroll(page, handoff.credential, password, initialPolicy === 'required');
    await nativeLogin(page, email, password, codes[0]);
    await page.goto('/settings');
    await expect(page.getByTestId('logout-button')).toBeVisible();
    const before = bearer();
    expect(before).not.toBeNull();

    if (initialPolicy === 'optional') {
        // The administrator holds a password-only session; the operator now requires MFA.
        expect(codes).toEqual([]);
        await restartWith('required');
        expect((await page.request.get('/api/v1/auth/me', { headers: { Authorization: before! } })).status()).toBe(401);
        await page.reload();
        await expect(page).toHaveURL(/\/login/);
        // The next login enrolls a factor before any session is issued.
        await signIn(page);
        await page.getByRole('button', { name: /show setup key/i }).click();
        expect((await page.request.get('/api/v1/auth/me')).status()).toBe(401);
        const key = await page.getByLabel(/authenticator setup key/i).inputValue();
        await page.getByLabel(/authentication code/i).fill(nativeTotp(key));
        await page.getByRole('button', { name: /^verify$/i }).click();
        const list = page.getByRole('list').getByRole('listitem');
        await expect(list).toHaveCount(10);
        const enrolled = await list.allTextContents();
        await page.getByRole('button', { name: /I have saved my codes/i }).click();
        await expect(page.getByText(/Your account is ready/)).toBeVisible();
        await signIn(page, enrolled[0]);
    } else {
        // Relaxing the policy keeps the confirmed factor mandatory for this account.
        await restartWith('optional');
        await page.reload();
        await expect(page.getByTestId('logout-button')).toBeVisible();
        await page.getByTestId('logout-button').click();
        await expect(page).toHaveURL(/\/login/);
        await signIn(page);
        await expect(page.getByLabel(/verification method/i)).toBeVisible();
        expect((await page.request.get('/api/v1/auth/me')).status()).toBe(401);
        await page.getByLabel(/verification method/i).selectOption('recovery_code');
        await page.getByLabel(/^backup code/i).fill(codes[1]);
        await page.getByRole('button', { name: /^verify$/i }).click();
    }
    await expect(page.getByTestId('logout-button')).toBeVisible();
    const config = nativeAuthConfigSchema.parse(await (await request.get('/api/v1/auth/config')).json());
    expect(config.local_mfa_policy).toBe(initialPolicy === 'optional' ? 'required' : 'optional');
    await context.close();
    expect(egress.requests).toBeGreaterThan(0);
    expect(egress.attempts).toEqual([]);
    completed = true;
});
