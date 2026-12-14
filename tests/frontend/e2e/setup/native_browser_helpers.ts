import { createHmac } from 'node:crypto';
import { spawn, execFileSync, type ChildProcess } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, type BrowserContext, type Page } from '@playwright/test';
import { z } from 'zod';

export const nativeAuthConfigSchema = z.object({
    identity: z.object({ mode: z.string().optional() }).optional(),
    password_login_enabled: z.boolean().optional(),
    local_mfa_policy: z.enum(['required', 'optional']).optional(),
});

export const nativeHandoffSchema = z.object({ credential: z.string().min(1) });

export function nativeTotp(secret: string): string {
    const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
    const bits = [...secret.toUpperCase().replace(/=+$/, '')].map((letter) => alphabet.indexOf(letter).toString(2).padStart(5, '0')).join('');
    const key = Buffer.from(bits.match(/.{8}/g)!.map((byte) => Number.parseInt(byte, 2)));
    const counter = Buffer.alloc(8);
    counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30_000)));
    const digest = createHmac('sha1', key).update(counter).digest();
    const offset = digest[digest.length - 1] & 15;
    return ((digest.readUInt32BE(offset) & 0x7fffffff) % 1_000_000).toString().padStart(6, '0');
}
export async function nativeEnroll(page: Page, credential: string, password: string, required: boolean) {
    await page.goto(`/auth/local/enroll#${credential}`);
    await page.getByLabel(/new password/i).fill(password);
    await page.getByRole('button', { name: /^continue$/i }).click();
    if (!required) {
        await expect(page.getByText(/Your password is set/)).toBeVisible();
        return [];
    }
    await page.getByRole('button', { name: /show setup key/i }).click();
    const key = await page.getByLabel(/authenticator setup key/i).inputValue();
    await page.getByLabel(/authentication code/i).fill(nativeTotp(key));
    await page.getByRole('button', { name: /^verify$/i }).click();
    const codes = page.getByRole('list').getByRole('listitem');
    await expect(codes).toHaveCount(10);
    const result = await codes.allTextContents();
    await page.getByRole('button', { name: /I have saved my codes/i }).click();
    return result;
}
// POST /api/v1/auth/login allows 5 requests per source per minute (rate-limit policy);
// every browser context here shares one loopback source, so pace sign-ins below it.
const recentLogins: number[] = [];
export async function throttleNativeLogin() {
    const windowMs = 61_000;
    while (recentLogins.length && Date.now() - recentLogins[0] > windowMs) recentLogins.shift();
    if (recentLogins.length >= 4) {
        await new Promise((ready) => setTimeout(ready, windowMs - (Date.now() - recentLogins[0]) + 250));
        recentLogins.shift();
    }
    recentLogins.push(Date.now());
}
export async function nativeLogin(page: Page, email: string, password: string, backup?: string) {
    await throttleNativeLogin();
    await page.goto('/login');
    await page.getByLabel(/^email/i).fill(email);
    await page.getByLabel(/^password/i).fill(password);
    await page.getByRole('button', { name: /^sign in$/i }).click();
    if (backup) {
        await page.getByLabel(/verification method/i).selectOption('recovery_code');
        await page.getByLabel(/^backup code/i).fill(backup);
        await page.getByRole('button', { name: /^verify$/i }).click();
    }
    await expect(page.getByTestId('logout-button')).toBeVisible();
}

/**
 * Browser half of the native negative-network evidence (#208, ADR-019 §5).
 * Every request leaving a native browser context is recorded; any request to a
 * non-loopback host (Microsoft identity/Graph included) or any MSAL/Entra module
 * load is an attempt. The backend half is test_native_negative_network.py.
 */
export interface NativeEgressAttempt { spec: string; url: string; classification: 'external' | 'microsoft-identity' | 'msal-module' }

const loopbackHosts = new Set(['localhost', '127.0.0.1', '[::1]', '::1']);
const microsoftIdentity = /(^|\.)(microsoftonline\.(com|us|de|cn)|microsoft\.(com|us)|windows\.net|live\.com|msauth\.net|msftauth\.net|msidentity\.com|onmicrosoft\.com|b2clogin\.(com|cn|us|de)|ciamlogin\.com|chinacloudapi\.cn|usgovcloudapi\.net|sovcloud-identity\.(fr|de|sg))$/i;
const msalModule = /msal|\/services\/entraAuth/i;

export function classifyNativeRequest(raw: string): NativeEgressAttempt['classification'] | null {
    let url: URL;
    try { url = new URL(raw); } catch { return null; }
    if (!/^(https?|wss?):$/.test(url.protocol)) return null;
    if (microsoftIdentity.test(url.hostname)) return 'microsoft-identity';
    if (!loopbackHosts.has(url.hostname)) return 'external';
    return msalModule.test(url.pathname) ? 'msal-module' : null;
}

export class NativeEgressLog {
    readonly attempts: NativeEgressAttempt[] = [];
    readonly spec: string;
    requests = 0;
    constructor(spec: string) { this.spec = spec; }
    track(context: BrowserContext) {
        context.on('request', (request) => {
            this.requests += 1;
            const classification = classifyNativeRequest(request.url());
            if (classification) this.attempts.push({ spec: this.spec, url: request.url(), classification });
        });
        return context;
    }
}

const browserEvidenceSchema = z.object({
    git_sha: z.string(),
    specs: z.record(z.string(), z.object({ completed: z.boolean(), requests: z.number(), attempts: z.array(z.unknown()) })),
});

/** Merge one spec's browser evidence into tests/results/identity-negative-network/native-browser-<policy>.json. */
export function writeNativeEgressEvidence(log: NativeEgressLog, policy: string, completed: boolean) {
    const repository = resolve(__dirname, '../../../..');
    const directory = process.env.NATIVE_E2E_RESULTS_DIR ?? resolve(repository, 'tests/results/identity-negative-network');
    const path = resolve(directory, `native-browser-${policy}.json`);
    const gitSha = process.env.GITHUB_SHA ?? execFileSync('git', ['rev-parse', 'HEAD'], { cwd: repository, encoding: 'utf8' }).trim();
    let specs: z.infer<typeof browserEvidenceSchema>['specs'] = {};
    if (existsSync(path)) {
        const previous = browserEvidenceSchema.safeParse(JSON.parse(readFileSync(path, 'utf8')));
        if (previous.success && previous.data.git_sha === gitSha) specs = previous.data.specs;
    }
    specs[log.spec] = { completed, requests: log.requests, attempts: log.attempts };
    const entries = Object.values(specs);
    mkdirSync(directory, { recursive: true });
    writeFileSync(path, `${JSON.stringify({
        schema_version: 1,
        lane: `custom-process-${policy}`,
        mfa_policy: policy,
        layer: 'browser',
        phases: ['login', 'refresh', 'administration', 'status'],
        hosts_checked: ['every non-loopback host', microsoftIdentity.source, `module:${msalModule.source}`],
        attempts: entries.flatMap((entry) => entry.attempts),
        status: entries.every((entry) => entry.completed && entry.attempts.length === 0) ? 'PASS' : 'FAIL',
        generated_at: new Date().toISOString().replace(/\.\d{3}Z$/, '+00:00'),
        git_sha: gitSha,
        specs,
    }, null, 2)}\n`);
}

/** The bearer a page last sent, so a test can prove the old access token is refused. */
export function latestBearer(page: Page): () => string | null {
    let bearer: string | null = null;
    page.on('request', (request) => {
        const header = request.headers().authorization;
        if (header?.startsWith('Bearer ')) bearer = header;
    });
    return () => bearer;
}

/** Spec-owned native API process, so a test can change configuration and restart it. */
export async function startNativeBackend(python: string, root: string, port: string, policy?: 'required' | 'optional') {
    const args = [resolve(__dirname, 'native_fixture.py'), 'serve', '--root', root, '--port', port];
    const server = spawn(python, policy ? [...args, '--mfa-policy', policy] : args, { stdio: 'ignore' });
    const deadline = Date.now() + 60_000;
    while (Date.now() < deadline) {
        if (server.exitCode !== null) throw new Error(`native API exited with ${server.exitCode}`);
        try {
            const response = await fetch(`http://127.0.0.1:${port}/api/v1/auth/config`);
            if (response.ok) return server;
        } catch { /* not listening yet */ }
        await new Promise((ready) => setTimeout(ready, 250));
    }
    server.kill('SIGKILL');
    throw new Error('native API did not become ready');
}

export async function stopNativeBackend(server: ChildProcess) {
    if (server.exitCode !== null) return;
    const exited = new Promise((done) => server.once('exit', done));
    server.kill('SIGTERM');
    await Promise.race([exited, new Promise((done) => setTimeout(done, 15_000))]);
    if (server.exitCode === null) server.kill('SIGKILL');
}
